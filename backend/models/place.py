
from sqlalchemy import (
    Column,
    Text,
    Boolean,
    Float,
    Integer,
    text,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB

from database import Base

class Place(Base):
    __tablename__ = "places"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()")
    )

    name = Column(Text, nullable=False)
    description = Column(Text)
    city = Column(Text, nullable=False)
    address = Column(Text)

    category = Column(JSONB, default=dict)

    latitude = Column(Float)
    longitude = Column(Float)

    ticket_price = Column(JSONB, default=dict)
    opening_hours = Column(JSONB, default=dict)
    average_visit = Column(Integer)

    documents = Column(JSONB, default=list, nullable=False)

    is_active = Column(Boolean, default=True)
