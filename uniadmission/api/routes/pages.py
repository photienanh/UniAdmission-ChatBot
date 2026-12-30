"""Các trang HTML."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from uniadmission.api.deps import NO_CACHE, CurrentUser, current_user
from uniadmission.core.config import PACKAGE_DIR
from uniadmission.database.models import User
from uniadmission.database.repositories import chats

router = APIRouter(default_response_class=HTMLResponse, include_in_schema=False)
templates = Jinja2Templates(PACKAGE_DIR / "web" / "templates")


def _page(request: Request, name: str, **context) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context, headers=NO_CACHE)


async def _signed_in_user(request: Request) -> User | None:
    try:
        return await current_user(request)
    except HTTPException:
        return None


@router.get("/login", name="login")
async def login(request: Request):
    return _page(request, "login.html")


@router.get("/register", name="register")
async def register(request: Request):
    return _page(request, "register.html")


@router.get("/delete_account", name="delete_account")
async def delete_account(request: Request, user: CurrentUser):
    return _page(request, "delete_account.html", current_user=user)


@router.get("/", name="landing")
async def landing(request: Request):
    return _page(request, "landing.html", current_user=await _signed_in_user(request))


@router.get("/chat", name="chat")
async def chat(request: Request):
    user = await _signed_in_user(request)
    if user is None:
        return RedirectResponse("/login")
    return _page(request, "index.html", current_user=user)


@router.get("/chat/{session_id}", name="chat_session")
async def chat_session(request: Request, session_id: str):
    """Mở thẳng một cuộc trò chuyện. Link hỏng, đã xoá hay của người khác đều về trang chat mới."""
    try:
        session_id = str(UUID(session_id))
    except ValueError:
        return RedirectResponse("/chat")
    user = await _signed_in_user(request)
    if user is None:
        return RedirectResponse(f"/login?next=/chat/{session_id}")
    if await chats.get_session(session_id, user.id) is None:
        return RedirectResponse("/chat")
    return _page(request, "index.html", current_user=user, opening=True)
