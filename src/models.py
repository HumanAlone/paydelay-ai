from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel


class SourceStatus(BaseModel):
    status: str
    source_as_of: datetime
    captured_at: datetime


class Request(BaseModel):
    record_id: str
    request_uuid: str
    request_number: str
    client: str
    nominal_minor: Optional[int] = None
    due_date: date
    accepts_completed_etrn: bool = False


class MoneyEvent(BaseModel):
    event_id: str
    request_uuid: str
    source_id: str
    event_type: str
    amount_minor: int
    event_date: date


class Document(BaseModel):
    record_id: str
    request_uuid: str
    source_id: str
    delivery_set_status: str
    etrn_number: Optional[str] = None
    etrn_status: str = "NONE"


class Comment(BaseModel):
    comment_id: str
    request_uuid: Optional[str] = None
    request_number: Optional[str] = None
    text: str = ""


class Snapshot(BaseModel):
    checked_at: datetime
    currency: str
    sources: dict[str, SourceStatus]
    requests: List[Request]
    money_events: List[MoneyEvent] = []
    documents: List[Document] = []
    comments: List[Comment] = []
