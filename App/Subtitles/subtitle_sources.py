"""Read timed forced subtitles and optionally look up exact OpenSubtitles matches."""

import bisect
import json
import re
import struct
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API_HOST = "api.opensubtitles.com"
USER_AGENT = "MediaForge v3.5.0"
MAX_RESPONSE = 4 * 1024 * 1024
TIMESTAMP = r"(\d{1,3}):([0-5]\d):([0-5]\d)[,.](\d{3})"
TIMING = re.compile(rf"^{TIMESTAMP}\s*-->\s*{TIMESTAMP}(?:\s+.*)?$")


def read_srt(data, duration, source):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError:
            text = data.decode("cp1252")
    cues = []
    for block in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n").replace("\r", "\n").strip()):
        lines = block.splitlines()
        position = 1 if lines and lines[0].strip().isdigit() else 0
        timing = TIMING.fullmatch(lines[position].strip()) if position < len(lines) else None
        if timing:
            h, m, s, ms, end_h, end_m, end_s, end_ms = map(int, timing.groups())
            start = h * 3600 + m * 60 + s + ms / 1000
            end = min(duration, end_h * 3600 + end_m * 60 + end_s + end_ms / 1000)
            dialogue = "\n".join(lines[position + 1:]).strip()
            if dialogue and round(end * 1000) > round(start * 1000):
                cues.append((start, end, dialogue, source))
    return sorted(cues)


def read_reference(path, duration):
    with path.open("rb") as file:
        data = file.read(MAX_RESPONSE + 1)
    if len(data) > MAX_RESPONSE:
        raise ValueError("The selected reference SRT exceeds 4 MiB.")
    cues = read_srt(data, duration, "local SRT")
    if not cues:
        raise ValueError("The selected reference SRT has no valid cues in the video timeline.")
    return cues


def merge_cues(preferred, additions):
    """Keep preferred timings and add cues that cover distinct dialogue."""
    cues = sorted(preferred)
    starts = [cue[0] for cue in cues]
    longest = max((end - start for start, end, _, _ in cues), default=0)
    for cue in sorted(additions):
        start, end, text, _ = cue
        key = " ".join(re.findall(r"\w+", text.casefold()))
        lower = bisect.bisect_left(starts, start - max(longest, 0.35))
        upper = bisect.bisect_left(starts, end + 0.35)
        duplicate = False
        for other_start, other_end, other_text, _ in cues[lower:upper]:
            overlap = min(end, other_end) - max(start, other_start)
            if overlap >= 0.4 * min(end - start, other_end - other_start):
                duplicate = True
                break
            if overlap >= -0.35 and key and key == " ".join(re.findall(r"\w+", other_text.casefold())):
                duplicate = True
                break
        if not duplicate:
            position = bisect.bisect_right(starts, start)
            starts.insert(position, start)
            cues.insert(position, cue)
            longest = max(longest, end - start)
    return cues


def title_parameters(stem, title_id=""):
    title_id = title_id.strip().casefold()
    episode = re.search(r"(?i)(?<![a-z0-9])s(\d{1,2})e(\d{1,3})(?!\d)", stem)
    # A manual ID can identify an episode directly. Filename tags on an
    # SxxEyy file usually identify the series.
    id_prefix = "parent_" if episode and not title_id else ""
    if title_id:
        if re.fullmatch(r"tt[0-9]{5,12}", title_id) and int(title_id[2:]):
            return {"imdb_id": int(title_id[2:])}
        if re.fullmatch(r"[0-9]{1,10}", title_id) and int(title_id):
            return {"tmdb_id": int(title_id)}
        raise ValueError("Enter a numeric TMDB ID or an IMDb ID beginning with tt.")
    imdb = re.search(r"(?i)(?<![a-z0-9])tt([0-9]{5,12})(?![a-z0-9])", stem)
    tmdb = re.search(r"(?i)(?<![a-z0-9])tmdb(?:id)?[-_=: ]+([0-9]{1,10})(?![a-z0-9])", stem)
    params = {}
    for provider, match in (("imdb", imdb), ("tmdb", tmdb)):
        if match and int(match[1]):
            params[f"{id_prefix}{provider}_id"] = int(match[1])
    if episode and params:
        params.update(season_number=int(episode[1]), episode_number=int(episode[2]))
    return params


def movie_hash(path):
    length = path.stat().st_size
    block_size = 65536
    if length < 2 * block_size:
        return None
    with path.open("rb") as file:
        first = file.read(block_size)
        file.seek(-block_size, 2)
        last = file.read(block_size)
    total = length + sum(value for (value,) in struct.iter_unpack("<Q", first + last))
    return f"{total & ((1 << 64) - 1):016x}"


def approved_url(url, api):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    hosts_match = host == API_HOST if api else host == "opensubtitles.com" or host.endswith(".opensubtitles.com")
    return parsed.scheme == "https" and hosts_match and not parsed.username and not parsed.password and parsed.port in (None, 443)


class SubtitleRedirect(HTTPRedirectHandler):
    def __init__(self, api):
        self.api = api

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not approved_url(newurl, self.api):
            raise ValueError("OpenSubtitles returned an unexpected redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, api_key=None, body=None):
    if not approved_url(url, api_key is not None):
        raise ValueError("OpenSubtitles returned an unexpected URL.")
    headers = {"User-Agent": USER_AGENT}
    payload = None
    if api_key is not None:
        headers.update({"Api-Key": api_key, "Accept": "application/json"})
    if body is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body).encode("utf-8")
    opener = build_opener(SubtitleRedirect(api_key is not None))
    with opener.open(Request(url, headers=headers, data=payload), timeout=12) as response:
        data = response.read(MAX_RESPONSE + 1)
    if len(data) > MAX_RESPONSE:
        raise ValueError("OpenSubtitles returned a response larger than 4 MiB.")
    return data


def api_request(endpoint, api_key, params=None, body=None):
    query = "?" + urlencode(sorted(params.items())) if params else ""
    return json.loads(fetch(f"https://{API_HOST}/api/v1/{endpoint}{query}", api_key, body))


def online_reference(path, duration, target, title_id, api_key, log):
    # Send IDs and the file fingerprint. No paths, filenames, audio or video are sent.
    params = title_parameters(path.stem, title_id)
    fingerprint = movie_hash(path)
    if not params and not fingerprint:
        log("Online lookup skipped because this file has no title ID or usable fingerprint.")
        return []
    common = {"languages": target, "foreign_parts_only": "only",
              "hearing_impaired": "exclude", "machine_translated": "exclude"}
    try:
        exact_results = []
        if fingerprint:
            exact_results = api_request("subtitles", api_key, {
                **common, "moviehash": fingerprint, "moviehash_match": "only",
            }).get("data", [])
        for entry in exact_results:
            item = entry.get("attributes", {})
            if (item.get("moviehash_match") is not True or item.get("foreign_parts_only") is not True
                    or item.get("language") != target or item.get("hearing_impaired")):
                continue
            files = item.get("files") or []
            if len(files) != 1 or not isinstance(files[0].get("file_id"), int):
                continue
            result = api_request("download", api_key, body={"file_id": files[0]["file_id"], "sub_format": "srt"})
            cues = read_srt(fetch(result["link"]), duration, "OpenSubtitles")
            if cues:
                log(f"OpenSubtitles matched this video file and supplied {len(cues)} forced cues.")
                return cues
            log("OpenSubtitles returned a matching file with no usable SRT cues.")
            break
        if params:
            log("OpenSubtitles title search: " + ", ".join(f"{key}={value}" for key, value in params.items()) + ".")
            titles = api_request("subtitles", api_key, {**common, **params}).get("data", [])
            for entry in titles[:3]:
                item = entry.get("attributes", {})
                link = item.get("url") or ""
                if approved_url(link, False):
                    log(f"Title-only subtitle match (check timing before importing): {link}")
            if not titles:
                log("OpenSubtitles found no forced subtitles for the title in the selected language.")
        log("OpenSubtitles found no usable exact-file match. Continuing with audio.")
    except HTTPError as error:
        hint = " Check the API key or download quota." if error.code in (401, 403, 406, 429) else ""
        log(f"OpenSubtitles returned HTTP {error.code}.{hint} Continuing with audio.")
    except (OSError, URLError, ValueError, KeyError, TypeError, AttributeError):
        log("OpenSubtitles lookup or download failed. Continuing with audio.")
    return []
