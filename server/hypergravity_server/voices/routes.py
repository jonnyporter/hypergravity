"""The voices for the apps. Contract: docs/plan/voices.md."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..localmodels.downloads import NoRoom
from ..rights import allow
from .service import FASTEST, MOST_TEXT, SLOWEST, VoiceError, Voices

Guard = Callable[..., Any]
Speed = Annotated[float, Field(ge=SLOWEST, le=FASTEST)]


class VoiceChoice(BaseModel):
    voice: str = Field(max_length=40)
    speed: Speed = 1.0


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MOST_TEXT)
    voice: str = Field(default="", max_length=40)
    speed: Speed | None = None
    small: bool = False


def register_voice_routes(app: FastAPI, require_auth: Guard) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    all_guards = [Depends(require_auth), allow("all")]

    def ours(request: Request) -> Voices:
        found: Voices = request.app.state.voices
        return found

    @app.get("/api/voices", dependencies=look_guards)
    async def get_voices(request: Request) -> dict[str, Any]:
        return ours(request).about()

    @app.put("/api/voices/choice", dependencies=all_guards)
    async def choose_voice(body: VoiceChoice, request: Request) -> dict[str, Any]:
        try:
            await ours(request).choose(body.voice, body.speed)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="unknown voice") from exc
        return ours(request).about()

    @app.post("/api/voices/download", dependencies=all_guards)
    async def download_voices(request: Request) -> dict[str, Any]:
        try:
            await ours(request).get()
        except NoRoom as exc:
            raise HTTPException(status_code=507, detail=str(exc)) from exc
        return ours(request).about()

    @app.delete("/api/voices/download", dependencies=all_guards)
    async def stop_voices(request: Request) -> dict[str, Any]:
        await ours(request).stop()
        return ours(request).about()

    @app.delete("/api/voices", dependencies=all_guards)
    async def remove_voices(request: Request) -> dict[str, Any]:
        await ours(request).remove()
        return ours(request).about()

    @app.get("/api/voices/{voice}/sample", dependencies=look_guards)
    async def get_voice_sample(voice: str, request: Request) -> FileResponse:
        file = ours(request).sample(voice)
        if file is None:
            raise HTTPException(status_code=404, detail="unknown voice")
        return FileResponse(file, media_type="audio/mp4")

    @app.post("/api/voices/speak", dependencies=look_guards)
    async def speak(body: SpeakRequest, request: Request) -> Response:
        """The sound of a few sentences, spoken by the chosen voice unless another one is named."""
        try:
            sound = await ours(request).speak(body.text, body.voice, body.speed, small=body.small)
        except VoiceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Response(sound, media_type="audio/mp4" if body.small else "audio/wav", headers={"Cache-Control": "no-store"})
