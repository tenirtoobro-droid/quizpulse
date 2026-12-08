import re
from mimetypes import guess_type
from pathlib import PurePosixPath

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.core.files.storage import default_storage
from django.db import connection
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.urls import include, path


def health_check(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return JsonResponse({"status": "ok"})


MEDIA_CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".ogv": "video/ogg",
}
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def question_media(request, media_path):
    normalized = PurePosixPath(media_path)
    parts = normalized.parts
    if normalized.is_absolute() or not parts or any(p in ("", ".", "..") for p in parts):
        raise Http404
    storage_path = f"question_media/{'/'.join(parts)}"
    content_type = MEDIA_CONTENT_TYPES.get(
        normalized.suffix.lower(), guess_type(storage_path)[0] or "application/octet-stream"
    )
    try:
        size = default_storage.size(storage_path)
        media_file = default_storage.open(storage_path, "rb")
    except (FileNotFoundError, OSError) as exc:
        raise Http404 from exc

    # Byte ranges are required by iOS Safari to play video and let players seek.
    match = RANGE_RE.match(request.headers.get("Range", "").strip())
    if match and size > 0 and (match.group(1) or match.group(2)):
        start_raw, end_raw = match.groups()
        if start_raw:
            start = int(start_raw)
            end = min(int(end_raw), size - 1) if end_raw else size - 1
        else:  # suffix range: the last N bytes
            start = max(0, size - int(end_raw))
            end = size - 1
        if start >= size or start > end:
            media_file.close()
            response = HttpResponse(status=416)
            response["Content-Range"] = f"bytes */{size}"
            return response
        with media_file:
            media_file.seek(start)
            chunk = media_file.read(end - start + 1)
        response = HttpResponse(chunk, status=206, content_type=content_type)
        response["Content-Range"] = f"bytes {start}-{end}/{size}"
    else:
        response = FileResponse(media_file, content_type=content_type)
        response["Content-Length"] = str(size)
    response["Accept-Ranges"] = "bytes"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = "inline"
    return response


urlpatterns = [
    path("healthz/", health_check, name="healthcheck"),
    path("media/question_media/<path:media_path>", question_media, name="question_media"),
    path(settings.ADMIN_URL, admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("arena/", include("arena.urls")),
    path("", include("quizzes.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
