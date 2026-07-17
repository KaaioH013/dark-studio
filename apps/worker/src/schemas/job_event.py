from datetime import datetime
from pydantic import BaseModel, ConfigDict


class JobEventRead(BaseModel):
    id: int
    job_id: str
    sequence: int
    operation: str
    label: str
    status: str
    progress_percent: int | None
    data: dict | None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)
