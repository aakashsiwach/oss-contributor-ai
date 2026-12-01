from typing import Literal

from pydantic import BaseModel, Field

RepositorySort = Literal["updated", "stars", "forks", "help-wanted-issues"]
IssueSort = Literal["updated", "comments", "created"]
SortOrder = Literal["desc", "asc"]


class HealthResponse(BaseModel):
    status: str
    service: str


class ErrorResponse(BaseModel):
    detail: str


class RepositoryItem(BaseModel):
    id: int
    full_name: str
    description: str | None = None
    html_url: str
    language: str | None = None
    stargazers_count: int = Field(default=0, ge=0)
    open_issues_count: int = Field(default=0, ge=0)
    updated_at: str | None = None


class RepositorySearchResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=10, ge=1, le=30)
    incomplete_results: bool = False
    items: list[RepositoryItem]


class IssueItem(BaseModel):
    id: int
    number: int
    title: str
    html_url: str
    state: str
    repository_url: str
    labels: list[str]
    comments: int = Field(default=0, ge=0)
    updated_at: str | None = None


class IssueSearchResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=10, ge=1, le=30)
    incomplete_results: bool = False
    items: list[IssueItem]
