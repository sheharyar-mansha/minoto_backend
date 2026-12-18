from pydantic import BaseModel, Field


class ConfidentialCountOut(BaseModel):
    meeting_id: str
    count: int  # confidential pieces in this meeting (no content without the password)


class ConfidentialUnlockIn(BaseModel):
    owner_password: str = Field(min_length=1, max_length=128)


class ConfidentialItemOut(BaseModel):
    id: str
    start_sec: float
    end_sec: float
    label_name: str  # speaker tag
    matched_contact_id: str | None = None
    match_status: str
    text: str


class ConfidentialOut(BaseModel):
    meeting_id: str
    title: str
    items: list[ConfidentialItemOut]
