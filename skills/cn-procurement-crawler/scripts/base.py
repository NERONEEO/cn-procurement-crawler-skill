from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date


class BaseCrawler(ABC):
    crawler_name = "base-crawler"

    @abstractmethod
    def fetch_announcements(
        self,
        *,
        regions: list[str],
        announcement_types: list[str],
        date_start: date | None = None,
        date_end: date | None = None,
        use_mock: bool = True,
    ) -> list[dict]:
        raise NotImplementedError
