from pydantic import BaseModel, Field


class BidCreate(BaseModel):
    auction_id: int = Field(..., gt=0, examples=[1])
    user_id: str = Field(..., min_length=1, examples=["user-1"])
    amount: float = Field(..., gt=0, examples=[150.0])


class BidResponse(BaseModel):
    status: str
    auction_id: int
    user_id: str
    amount: float
    previous_price: float
    current_price: float
    message: str
