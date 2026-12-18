from __future__ import annotations

import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Request, Response
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.diary_mood import suggest_diary_mood
from app.application.voice_diary import AUDIO_MEDIA_TYPES, MAX_AUDIO_BYTES, MOOD_OPTIONS, DiaryConflict
from app.web.dependencies import page_context, templates
from app.web.security import require_csrf


router = APIRouter()
EntryID = Annotated[int, Path(gt=0, le=2**63 - 1)]


@router.get("/diary")
def diary_page(request: Request):
    transcriber = request.app.state.diary_transcriber
    return templates(request).TemplateResponse(
        request=request,
        name="diary.html",
        context=page_context(
            request,
            page_title="Diary",
            entries=request.app.state.voice_diary.list_entries(),
            mood_options=list(MOOD_OPTIONS),
            transcription_available=transcriber is not None and transcriber.available,
        ),
    )


@router.post("/diary/entries", status_code=201)
async def create_entry(request: Request):
    require_csrf(request, request.headers.get("X-CSRF-Token"))
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in AUDIO_MEDIA_TYPES:
        raise HTTPException(415, "Record in a supported format: WebM, MP4, or Ogg.")

    raw_key = request.headers.get("Idempotency-Key")
    try:
        recording_key = str(UUID(raw_key)) if raw_key is not None else None
    except ValueError:
        raise HTTPException(400, "Invalid recording ID. Try again.") from None

    length = request.headers.get("content-length")
    if length is not None:
        try:
            declared_bytes = int(length)
        except ValueError:
            raise HTTPException(400, "Invalid recording size.") from None
        if declared_bytes < 0:
            raise HTTPException(400, "Invalid recording size.")
        if declared_bytes > MAX_AUDIO_BYTES:
            raise HTTPException(413, "The recording exceeds the 10 MB limit.")

    audio = bytearray()
    async for chunk in request.stream():
        if len(audio) + len(chunk) > MAX_AUDIO_BYTES:
            raise HTTPException(413, "The recording exceeds the 10 MB limit.")
        audio.extend(chunk)
    try:
        entry_id = await run_in_threadpool(
            request.app.state.voice_diary.record, media_type, bytes(audio), recording_key
        )
    except DiaryConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"id": entry_id}


@router.post("/diary/entries/{entry_id}/transcribe")
def transcribe_entry(entry_id: EntryID, request: Request):
    require_csrf(request, request.headers.get("X-CSRF-Token"))
    transcriber = request.app.state.diary_transcriber
    if transcriber is None or not transcriber.available:
        raise HTTPException(503, "Local transcription is not set up on this PC yet.")
    try:
        media_type, audio = request.app.state.voice_diary.read_audio(entry_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    try:
        transcript = transcriber.transcribe(media_type, audio).strip()
    except BlockingIOError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (ImportError, OSError, RuntimeError):
        raise HTTPException(503, "Local transcription couldn’t start. Check the model setup.") from None
    if not transcript:
        raise HTTPException(422, "No clear speech was detected in this memo.")
    suggestion = suggest_diary_mood(transcript)
    return {
        "transcript": transcript,
        "mood": {"emoji": suggestion[0], "label": suggestion[1]} if suggestion else None,
    }


async def _entry_form(request: Request, *, editing: bool = False):
    async with request.form(max_files=0, max_fields=4) as form:
        require_csrf(request, form.get("csrf_token"))
        allowed = {"csrf_token", "revision"}
        if editing:
            allowed.update(("transcript", "mood"))
        if len(form.multi_items()) != len(form) or form.keys() - allowed:
            raise ValueError("Check the memo fields and try again.")
        return form


def _conflict(request: Request, exc: DiaryConflict):
    return templates(request).TemplateResponse(
        request=request, name="error.html", status_code=409, context={"status": 409, "message": str(exc)},
    )


@router.post("/diary/entries/{entry_id}/edit")
async def edit_entry(entry_id: EntryID, request: Request):
    form = await _entry_form(request, editing=True)
    try:
        await run_in_threadpool(request.app.state.voice_diary.edit, entry_id, form.get("transcript"),
                                form.get("mood"), revision=form.get("revision"))
    except DiaryConflict as exc:
        return _conflict(request, exc)
    return RedirectResponse(f"/diary#entry-{entry_id}", status_code=303)


@router.post("/diary/entries/{entry_id}/delete")
async def delete_entry(entry_id: EntryID, request: Request):
    form = await _entry_form(request)
    try:
        await run_in_threadpool(request.app.state.voice_diary.delete, entry_id, revision=form.get("revision"))
    except DiaryConflict as exc:
        return _conflict(request, exc)
    return RedirectResponse("/diary", status_code=303)


@router.post("/diary/entries/{entry_id}/today-mood")
async def use_today_mood(entry_id: EntryID, request: Request):
    form = await _entry_form(request)
    try:
        mood = await run_in_threadpool(request.app.state.voice_diary.read_mood, entry_id, revision=form.get("revision"))
    except DiaryConflict as exc:
        return _conflict(request, exc)
    if not mood:
        return RedirectResponse(f"/diary?error=Save+a+mood+first#entry-{entry_id}", status_code=303)
    await run_in_threadpool(request.app.state.profile_store.set_mood, mood)
    return RedirectResponse("/?message=Today%27s+mood+updated", status_code=303)


@router.get("/diary/entries/{entry_id}/audio")
def entry_audio(entry_id: EntryID, request: Request):
    media_type, audio = request.app.state.voice_diary.read_audio(entry_id)
    headers = {"Accept-Ranges": "bytes"}
    requested_range = request.headers.get("range")
    if requested_range is None or "if-range" in request.headers:
        return Response(audio, headers=headers, media_type=media_type)

    total = len(audio)
    bounds = _range_bounds(requested_range, total)
    if bounds is None:
        headers["Content-Range"] = f"bytes */{total}"
        return Response(status_code=416, headers=headers)
    first, last = bounds
    headers["Content-Range"] = f"bytes {first}-{last}/{total}"
    return Response(audio[first : last + 1], 206, headers=headers, media_type=media_type)


def _range_bounds(header: str, size: int) -> tuple[int, int] | None:
    if len(header) > 128:
        return None
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", header.strip(), re.IGNORECASE)
    if match is None:
        return None
    start, end = match.groups()
    if start:
        first = int(start)
        last = min(int(end), size - 1) if end else size - 1
        return (first, last) if first <= last else None
    if end and int(end) > 0 and size:
        return max(0, size - int(end)), size - 1
    return None
