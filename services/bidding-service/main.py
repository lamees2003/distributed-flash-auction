import asyncio
import os
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, HTTPException, status

from schemas import BidCreate, BidResponse

AUCTION_SERVICE_URL = os.getenv("AUCTION_SERVICE_URL", "http://localhost:8000")
REQUEST_TIMEOUT_SECONDS = 2.0
MAX_RETRIES = 3
BASE_BACKOFF_SECONDS = 0.5

app = FastAPI(title="Bidding Service")


async def request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    json: dict | None = None,
) -> httpx.Response:
    """Send an HTTP request with timeout and exponential backoff retries."""
    last_error: Exception | None = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = await client.request(
                method=method,
                url=url,
                json=json,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            if response.status_code >= 500:
                raise httpx.HTTPStatusError(
                    f"Auction service returned {response.status_code}",
                    request=response.request,
                    response=response,
                )
            return response
        except (httpx.TimeoutException, httpx.RequestError, httpx.HTTPStatusError) as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                delay = BASE_BACKOFF_SECONDS * (2 ** (attempt - 1))
                await asyncio.sleep(delay)

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"Auction service is unavailable after {MAX_RETRIES} attempts: {last_error}",
    )


def _extract_error_detail(response: httpx.Response, fallback: str) -> str:
    try:
        data = response.json()
        if isinstance(data, dict) and "detail" in data:
            return str(data["detail"])
    except ValueError:
        pass
    return fallback


def _is_auction_expired(ends_at_raw: str) -> bool:
    ends_at = datetime.fromisoformat(ends_at_raw.replace("Z", "+00:00"))
    if ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) >= ends_at


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "bidding-service"}


@app.post("/bids", response_model=BidResponse, status_code=status.HTTP_201_CREATED)
async def place_bid(payload: BidCreate):
    async with httpx.AsyncClient() as client:
        auction_url = f"{AUCTION_SERVICE_URL}/auctions/{payload.auction_id}"
        get_response = await request_with_retry(client, "GET", auction_url)

        if get_response.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Auction not found",
            )
        if get_response.status_code >= 400:
            raise HTTPException(
                status_code=get_response.status_code,
                detail=_extract_error_detail(get_response, "Failed to fetch auction"),
            )

        auction = get_response.json()

        if auction.get("status") != "ACTIVE" or _is_auction_expired(auction["ends_at"]):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Auction is closed or has already ended",
            )

        current_price = float(auction["current_price"])
        if payload.amount <= current_price:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Bid amount must be greater than current price ({current_price})",
            )

        update_url = f"{AUCTION_SERVICE_URL}/auctions/{payload.auction_id}/price"
        patch_response = await request_with_retry(
            client,
            "PATCH",
            update_url,
            json={"new_price": payload.amount, "user_id": payload.user_id},
        )

        if patch_response.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Auction not found",
            )
        if patch_response.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT):
            raise HTTPException(
                status_code=patch_response.status_code,
                detail=_extract_error_detail(patch_response, "Bid rejected by auction service"),
            )
        if patch_response.status_code >= 400:
            raise HTTPException(
                status_code=patch_response.status_code,
                detail=_extract_error_detail(patch_response, "Failed to update auction price"),
            )

    return BidResponse(
        status="accepted",
        auction_id=payload.auction_id,
        user_id=payload.user_id,
        amount=payload.amount,
        previous_price=current_price,
        current_price=payload.amount,
        message="Bid placed successfully",
    )
