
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

    # Stable natural key from the source dataset (for example "citadel_001").
    # The UUID primary key remains the internal join/FK target.
    external_id = Column(Text, nullable=False, unique=True)

    name = Column(Text, nullable=False)
    name_ar = Column(Text)
    description = Column(Text)
    description_ar = Column(Text)
    city = Column(Text, nullable=False)
    address = Column(Text)

    category = Column(JSONB, default=dict)

    latitude = Column(Float)
    longitude = Column(Float)

    ticket_price = Column(JSONB, default=dict)
    opening_hours = Column(JSONB, default=dict)
    average_visit = Column(Integer)

    # Editorial planning fields (1 = minor, 5 = must see). Seeded from
    # data/place_importance.json with verified=false until a human checks them;
    # the planner never hard-codes a city or place name.
    importance = Column(Integer)
    must_see = Column(Boolean)

    # "metadata" is a reserved attribute name on SQLAlchemy declarative models,
    # so expose the column through a differently named Python attribute.
    place_metadata = Column(
        "metadata",
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    price_status = Column(
        Text,
        nullable=False,
        default="unknown",
        server_default=text("'unknown'"),
    )
    hours_status = Column(
        Text,
        nullable=False,
        default="unknown",
        server_default=text("'unknown'"),
    )

    documents = Column(JSONB, default=list, nullable=False)

    is_active = Column(Boolean, default=True)
