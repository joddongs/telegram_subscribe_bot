from app.core.http import HttpClient
from app.db.models import SourceType
from app.sources.collectors.naver_blog import NaverBlogCollector
from app.sources.collectors.youtube import YouTubeCollector


class SourceCollectorService:
    def __init__(self, http: HttpClient, youtube_api_key: str):
        self.youtube = YouTubeCollector(http, youtube_api_key)
        self.naver = NaverBlogCollector(http)

    def get(self, source_type: SourceType):
        if source_type == SourceType.YOUTUBE:
            return self.youtube
        if source_type == SourceType.NAVERBLOG:
            return self.naver
        raise ValueError(f"unsupported source type: {source_type}")
