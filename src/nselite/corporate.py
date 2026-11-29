"""Corporate data: actions, announcements, board meetings, event calendar, annual reports, QIPs."""

import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal, TypedDict, cast

from ._files import as_date, unpack
from ._hosts import API_BASE, ARCHIVES_HOST
from ._http import Http
from .errors import NotAvailable

type Record = dict[str, Any]
type Segment = Literal["equities", "sme", "debt", "mf"]

type QipStage = Literal["listing", "in_principle"]

DATE_FMT = "%d-%m-%Y"
QIP_INDEX: dict[str, str] = {"listing": "FIQIPLS", "in_principle": "FIQIPIP"}
_DEFAULT_ARCHIVES = "https://nsearchives.nseindia.in"


class QipAllottee(TypedDict):
    """One allottee of a QIP, from the listing-stage XBRL file."""

    name: str
    category: str  # "Mutual Fund", "Foreign Portfolio Investor", "Insurance Company", ...
    shares: int | None
    pct_of_issue: float | None  # fraction of the issue: 0.175 is 17.5 %


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_qip_allottees(xml: bytes | str) -> list[QipAllottee]:
    """Allottees in a QIP listing-stage XBRL file, in filing order.

    Each allottee's facts share a context number: ``D_AllotteesN`` for name, category and
    percentage, ``I_AllotteesN`` for the share count.
    """
    root = ET.fromstring(xml)
    rows: dict[int, dict[str, str]] = {}
    for el in root:
        ref = el.get("contextRef") or ""
        head, _, num = ref.rpartition("_Allottees")
        if not num.isdigit() or head not in ("D", "I"):
            continue
        rows.setdefault(int(num), {})[_local(el.tag)] = (el.text or "").strip()
    out: list[QipAllottee] = []
    for n in sorted(rows):
        r = rows[n]
        if not r.get("NameOfAllottees"):
            continue
        shares, pct = r.get("NumberOfSharesAllotted"), r.get("PercentageOfTotalIssueSize")
        out.append(
            QipAllottee(
                name=r["NameOfAllottees"],
                category=r.get("CategoryOfAllotees", ""),
                shares=int(float(shares)) if shares else None,
                pct_of_issue=float(pct) if pct else None,
            )
        )
    return out


def date_range_params(
    params: dict[str, str | int], from_date: date | None, to_date: date | None
) -> dict[str, str | int]:
    """Add NSE's ``from_date`` / ``to_date`` (dd-mm-YYYY) when both are given."""
    if from_date and to_date:
        f, t = as_date(from_date), as_date(to_date)
        if f > t:
            raise ValueError(f"from_date {f} is after to_date {t}")
        params["from_date"] = f.strftime(DATE_FMT)
        params["to_date"] = t.strftime(DATE_FMT)
    return params


class CorporateMixin:
    """Corporate-filing methods mixed into :class:`nselite.NSE`."""

    _http: Http

    async def actions(
        self,
        segment: Segment = "equities",
        symbol: str | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> list[Record]:
        """Corporate actions (dividends, splits, bonus...). Forthcoming ones when no dates given."""
        params: dict[str, str | int] = {"index": segment}
        if symbol:
            params["symbol"] = symbol.upper()
        date_range_params(params, from_date, to_date)
        return await self._http.get_json(f"{API_BASE}/corporates-corporateActions", params)

    async def announcements(
        self,
        index: Literal["equities", "sme", "debt", "mf", "invitsreits"] = "equities",
        symbol: str | None = None,
        fno: bool = False,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> list[Record]:
        """Corporate announcements; today's when no dates given. ``fno`` limits to F&O stocks."""
        params: dict[str, str | int] = {"index": index}
        if symbol:
            params["symbol"] = symbol.upper()
        if fno:
            params["fo_sec"] = "true"
        date_range_params(params, from_date, to_date)
        return await self._http.get_json(f"{API_BASE}/corporate-announcements", params)

    async def board_meetings(
        self,
        index: Literal["equities", "sme"] = "equities",
        symbol: str | None = None,
        fno: bool = False,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> list[Record]:
        """Board meetings; forthcoming ones when no dates given."""
        params: dict[str, str | int] = {"index": index}
        if symbol:
            params["symbol"] = symbol.upper()
        if fno:
            params["fo_sec"] = "true"
        date_range_params(params, from_date, to_date)
        return await self._http.get_json(f"{API_BASE}/corporate-board-meetings", params)

    async def event_calendar(self, index: Literal["equities", "sme"] = "equities") -> list[Record]:
        """Upcoming corporate events (results, fund raising, AGMs...)."""
        return await self._http.get_json(f"{API_BASE}/event-calendar", {"index": index})

    async def annual_reports(
        self, symbol: str, segment: Literal["equities", "sme"] = "equities"
    ) -> dict[str, list[Record]]:
        """Annual report links per year (``data[i]["fileName"]`` -> :meth:`download_document`)."""
        return await self._http.get_json(
            f"{API_BASE}/annual-reports", {"index": segment, "symbol": symbol.upper()}
        )

    async def circulars(
        self,
        subject: str | None = None,
        dept_code: str | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> Record:
        """Exchange circulars; the last 7 days when no dates given. ``dept_code`` e.g. ``CMTR``."""
        to_date = as_date(to_date or date.today())
        from_date = as_date(from_date or to_date - timedelta(days=7))
        params = date_range_params({}, from_date, to_date)
        if subject:
            params["sub"] = subject
        if dept_code:
            params["dept"] = dept_code.upper()
        return await self._http.get_json(f"{API_BASE}/circulars", params)

    async def download_document(
        self, url: str, folder: Path, extract_files: list[str] | None = None
    ) -> Path:
        """Download any NSE document (annual report, filing). Zips are extracted and removed."""
        path = await self._http.download(url, folder / url.rsplit("/", 1)[-1])
        if path.suffix.lower() == ".zip":
            return await unpack(path, extract_files)
        return path

    async def qip_issues(
        self,
        stage: QipStage = "listing",
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> list[Record]:
        """Qualified institutional placements filed with NSE; the latest 100 when no dates given.

        ``listing``: completed issues, with ``dtOfBIDOpening`` / ``dtOfBIDClosing``,
        ``dtOfAllotmentOfShares``, ``issPricePerUnit``, ``noOfSharesAllotted``,
        ``finalAmountOfIssueSize`` (rupees), ``noOfAllottees`` and ``xmlFileName`` (the XBRL file
        that names the allottees, see :meth:`qip_allottees`). ``in_principle``: approvals sought
        before an issue, with the planned size. Records start in April 2023; one call covers any
        range. NSE repeats some filings: rows with an ``appId`` already seen are dropped.
        Dates are as the company filed them and are sometimes wrong (a past year or month).
        """
        if stage not in QIP_INDEX:
            raise ValueError(f"stage must be one of {sorted(QIP_INDEX)}, not {stage!r}")
        params = date_range_params({"index": QIP_INDEX[stage]}, from_date, to_date)
        res = await self._http.get_json(f"{API_BASE}/corporate-further-issues-qip", params)
        data = cast("Record", res).get("data") if isinstance(res, dict) else None
        if not isinstance(data, list):
            raise NotAvailable("corporate-further-issues-qip: no data list in response")
        rows = cast("list[Record]", data)
        seen: set[str] = set()
        out: list[Record] = []
        for row in rows:
            key = str(row.get("appId") or "")
            if key and key in seen:
                continue
            seen.add(key)
            out.append(row)
        return out

    async def qip_allottees(self, issue: Record | str) -> list[QipAllottee]:
        """Named allottees of one QIP: a :meth:`qip_issues` listing record or its XBRL URL."""
        url = issue if isinstance(issue, str) else issue.get("xmlFileName")
        if not url:
            raise NotAvailable("QIP record has no xmlFileName")
        if url.startswith(_DEFAULT_ARCHIVES):
            url = ARCHIVES_HOST + url[len(_DEFAULT_ARCHIVES) :]
        r = await self._http.get(url)
        if b"<xbrl" not in r.content[:4096].lower():
            raise NotAvailable(f"not an XBRL file: {url}")
        return parse_qip_allottees(r.content)
