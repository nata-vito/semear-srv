from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str = Field(description="Current API health status ('ok').")
    app: str = Field(description="Application name.")
    environment: str = Field(description="Active runtime environment.")
