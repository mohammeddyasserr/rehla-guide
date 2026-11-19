from pydantic import BaseModel, Field


class TripCreate(BaseModel):
    destination: str = Field(min_length=2, max_length=100)
    duration_days: int = Field(default=3, ge=1, le=30)
    budget: str = Field(default="medium", max_length=30)
    interests: list[str] = Field(default_factory=list)


class Trip(BaseModel):
    id: str
    destination: str
    duration_days: int
    budget: str
    interests: list[str]
