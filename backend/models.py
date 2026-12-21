import time
from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from db import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    email: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    pw_hash: Mapped[str] = mapped_column(String(200))
    created: Mapped[float] = mapped_column(Float, default=time.time)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)  # set by an admin: can't log in
    sessions = relationship("UserSession", cascade="all, delete-orphan")
    checks = relationship("Check", cascade="all, delete-orphan")


class UserSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires: Mapped[float] = mapped_column(Float)


class Check(Base):
    """One verification request. It can have several inputs (text now; image, pdf, url later)."""
    __tablename__ = "checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    input_type: Mapped[str] = mapped_column(String(10), default="text")  # text | image | pdf | url | mixed
    verdict: Mapped[str] = mapped_column(String(20))
    probability: Mapped[float] = mapped_column(Float)
    result: Mapped[dict] = mapped_column(JSONType)  # flexible: sentence scores now, image scores later
    created: Mapped[float] = mapped_column(Float, default=time.time)
    inputs = relationship("CheckInput", cascade="all, delete-orphan", lazy="selectin")


class CheckInput(Base):
    __tablename__ = "check_inputs"
    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("checks.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # text | image | pdf | url
    content: Mapped[str | None] = mapped_column(Text, nullable=True)  # text or extracted text
    url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)  # object-storage key
    mime: Mapped[str | None] = mapped_column(String(100), nullable=True)


class GuestUsage(Base):
    """Free checks used without an account, per guest cookie and per IP address per day."""
    __tablename__ = "guest_usage"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256 of the guest token or ip+day
    count: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[float] = mapped_column(Float, default=time.time)


class Feedback(Base):
    """A user's thumbs up or down on one answer, with what was checked, to find where we go wrong."""
    __tablename__ = "feedback"
    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int | None] = mapped_column(ForeignKey("checks.id", ondelete="CASCADE"), index=True, nullable=True)
    result_key: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)  # guest checks
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    vote: Mapped[str] = mapped_column(String(4))  # up | down
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer: Mapped[str] = mapped_column(String(60))
    text: Mapped[str] = mapped_column(Text)  # what was checked (first 2,000 characters)
    created: Mapped[float] = mapped_column(Float, default=time.time)
    reviewed: Mapped[float | None] = mapped_column(Float, nullable=True)  # when an admin marked it reviewed


class SharedResult(Base):
    """A result someone chose to share: a frozen public copy, opened at /r/<token>."""
    __tablename__ = "shared_results"
    token: Mapped[str] = mapped_column(String(32), primary_key=True)
    check_id: Mapped[int | None] = mapped_column(ForeignKey("checks.id", ondelete="CASCADE"), index=True, nullable=True)
    result_key: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)  # guest checks
    payload: Mapped[dict] = mapped_column(JSONType)
    views: Mapped[int] = mapped_column(Integer, default=0)
    created: Mapped[float] = mapped_column(Float, default=time.time)


class CheckEvent(Base):
    """One finished or failed check, for the admin overview. No text, link or image: only what
    kind of check it was, who (signed in or guest), how long it took and the answer shown."""
    __tablename__ = "check_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    created: Mapped[float] = mapped_column(Float, default=time.time, index=True)
    kind: Mapped[str] = mapped_column(String(10))           # text | url | image
    guest: Mapped[bool] = mapped_column(Boolean, default=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)  # False: the check failed with an error
    seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    tone: Mapped[str | None] = mapped_column(String(10), nullable=True)  # real | fake | mixed | unclear | ...
    claims: Mapped[int | None] = mapped_column(Integer, nullable=True)


class PasswordReset(Base):
    """A one-time password reset link: only its hash is stored, and it expires after 30 minutes."""
    __tablename__ = "password_resets"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires: Mapped[float] = mapped_column(Float)


class ContactMessage(Base):
    """A message sent through the contact form, read on the admin page."""
    __tablename__ = "contact_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    created: Mapped[float] = mapped_column(Float, default=time.time, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    name: Mapped[str] = mapped_column(String(60))
    email: Mapped[str] = mapped_column(String(120))
    topic: Mapped[str] = mapped_column(String(20))   # wrong-answer | bug | privacy | idea | other
    message: Mapped[str] = mapped_column(Text)
    handled: Mapped[float | None] = mapped_column(Float, nullable=True)


class AppSetting(Base):
    """Switches an admin can change while the site runs (e.g. web search on or off)."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))
