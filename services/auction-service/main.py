from fastapi import FastAPI, Depends, HTTPException, status
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field
from datetime import datetime, timedelta, timezone
from typing import List

from database import Base, engine, get_db
from models import Auction

Base.metadata.create_all(bind=engine)

app = FastAPI(title="Auction Service")

class AuctionCreate(BaseModel):
    title: str
    description: str | None = None
    starting_price: float
    duration_minutes: int = 10

class AuctionResponse(BaseModel):
    id: int
    title: str
    description: str | None
    starting_price: float
    current_price: float
    status: str
    ends_at: datetime

    class Config:
        from_attributes = True

@app.get("/health")
def health_check():
    return {"status": "ok", "service": "auction-service"}

@app.post("/auctions", response_model=AuctionResponse)
def create_auction(payload: AuctionCreate, db: Session = Depends(get_db)):
    ends_at = datetime.now(timezone.utc) + timedelta(minutes=payload.duration_minutes)
    auction = Auction(
        title=payload.title,
        description=payload.description,
        starting_price=payload.starting_price,
        current_price=payload.starting_price,
        ends_at=ends_at,
    )
    db.add(auction)
    db.commit()
    db.refresh(auction)
    return auction

@app.get("/auctions", response_model=List[AuctionResponse])
def list_auctions(db: Session = Depends(get_db)):
    return db.query(Auction).all()

@app.get("/auctions/{auction_id}", response_model=AuctionResponse)
def get_auction(auction_id: int, db: Session = Depends(get_db)):
    auction = db.query(Auction).filter(Auction.id == auction_id).first()
    if not auction:
        raise HTTPException(status_code=404, detail="Auction not found")
    return auction
class PriceUpdateRequest(BaseModel):
    new_price: float = Field(..., gt=0)
    user_id: str


@app.patch(
    "/auctions/{auction_id}/price",
    response_model=AuctionResponse,
    status_code=status.HTTP_200_OK,
)
def update_auction_price(
    auction_id: int,
    payload: PriceUpdateRequest,
    db: Session = Depends(get_db),
):
    auction = (
        db.query(Auction)
        .filter(Auction.id == auction_id)
        .with_for_update()
        .first()
    )

    if not auction:
        raise HTTPException(status_code=404, detail="Auction not found")

    now = datetime.now(timezone.utc)
    ends_at = auction.ends_at
    if ends_at is not None and ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=timezone.utc)

    if auction.status != "ACTIVE" or (ends_at is not None and ends_at <= now):
        raise HTTPException(status_code=409, detail="Auction is not active or has ended")

    if payload.new_price <= auction.current_price:
        raise HTTPException(
            status_code=409,
            detail="new_price must be strictly greater than current_price",
        )

    auction.current_price = payload.new_price
    if hasattr(auction, "highest_bidder_id"):
        auction.highest_bidder_id = payload.user_id
    elif hasattr(auction, "winner_id"):
        auction.winner_id = payload.user_id

    db.commit()
    db.refresh(auction)
    return auction