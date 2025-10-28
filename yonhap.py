import logging
import re
from bs4 import BeautifulSoup
from typing import List, Dict
from urllib.parse import urlparse
from models import ArticleData
from .base_scraper import BaseScraper
import yt_dlp
import os

logger = logging.getLogger(__name__)

class YonhapScraper(BaseScraper):
    """연합뉴스 스크레이퍼 (테스트 코드 기반 최종 통합 버전)"""
    
    def __init__(self):
        super().__init__()
        # User-Agent 등 헤더 설정은 BaseScraper를 따르므로 여기서 별도 설정 안 함
        self.base_url = 'https://www.yna.co.kr'
    
    def get_article_list(self, max_articles: int = 10) -> List[Dict[str, str]]:
        return self.search_articles(query="최신", max_articles=max_articles)

    def search_articles(self, query: str, start_date: str = None, 
                        end_date: str = None, max_articles: int = 20) -> List[Dict[str, str]]:
        logger.info(f"연합뉴스 API 검색 시작 - 키워드: '{query}', 기간: {start_date}~{end_date}")
        api_url = "https://ars.yna.co.kr/api/v2/search.basic"
        
        params = {
            'query': query, 'page_no': 1, 'page_size': max_articles * 2,
            'sort': 'date', 'channel': 'mwbasic_kr'
        }
        
        if start_date and end_date:
            params['sdate'] = start_date
            params['edate'] = end_date
        
        try:
            response = self.session.get(api_url, params=params, timeout=15)
            response.raise_for_status()
            data = response.json()
            
            result_list = data.get('YIB_KR_A', {}).get('result', []) + data.get('YIB_KR_M', {}).get('result', [])
            result_list.sort(key=lambda x: x.get('DATETIME', '0'), reverse=True)

            articles = []
            seen_cids = set()
            for item in result_list:
                if len(articles) >= max_articles: break
                
                cid = item.get('CID')
                if not cid or cid in seen_cids: continue
                seen_cids.add(cid)

                title = item.get('TITLE', '')
                if not title or len(title) < 10: continue
                
                url = f"https://www.yna.co.kr/view/{cid}"
                date_str = item.get('DATETIME', '')
                formatted_date = f"{date_str[:4]}.{date_str[4:6]}.{date_str[6:8]}" if len(date_str) >= 8 else ""
                
                articles.append({'url': url, 'title': title, 'date': formatted_date})

            logger.info(f"✅ 연합뉴스 검색 결과: {len(articles)}개 발견")
            return articles

        except Exception as e:
            logger.error(f"❌ 연합뉴스 API 검색 실패: {e}")
            return []

    def scrape_article_content(self, url: str, thumbnail_url: str = None, enable_whisper: bool = True) -> ArticleData:
        logger.info(f"연합뉴스 기사 스크래핑 시작: {url}")
        try:
            response = self.session.get(url, timeout=15)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, 'html.parser')

            title_tag = soup.select_one('h1.tit, h1.title')
            title = title_tag.get_text(strip=True) if title_tag else "제목 없음"

            content_area = soup.select_one('article.story-news, div.article')
            main_text = "본문을 찾을 수 없습니다."
            if content_area:
                for unwanted in content_area.select('script, style, aside, .writer-zone, .social-widget, .adrs, .comp-box, .related-zone, .keyword-zone, .stit, .ad-box, .copyright, .tit-box'):
                    unwanted.decompose()
                main_text = content_area.get_text(separator='\n', strip=True)

            # --- 미디어 다운로드 (테스트 코드의 _download_media 로직을 여기에 통합) ---
            image_paths = []
            for i, img_tag in enumerate(soup.select('figure.image-zone01 img[src], .img-con img[src]')):
                if i >= 5: break
                img_src = img_tag.get('src')
                if img_src:
                    # 이미지 다운로드 로직 직접 실행
                    img_path = self._download_yna_media(img_src, f"image_{i}", 'image')
                    if img_path: image_paths.append(img_path)

            video_paths = []
            if enable_whisper:
                video_tag = soup.select_one('video.vjs-tech[src], video#vjs_video_3_html5_api[src]')
                if video_tag and video_tag.get('src'):
                    video_url = video_tag.get('src')
                    # 비디오 다운로드 로직 직접 실행
                    video_path = self._download_yna_media(video_url, "video_0", 'video')
                    if video_path: video_paths.append(video_path)
            
            return ArticleData(url=url, title=title, main_text=main_text, image_paths=image_paths, video_paths=video_paths, source_url=url)

        except Exception as e:
            logger.error(f"❌ 연합뉴스 스크래핑 실패: {e}")
            return ArticleData(url=url, title="오류", main_text=f"스크래핑 실패: {e}", source_url=url)

    def _download_yna_media(self, url: str, file_prefix: str, media_type: str):
        """테스트 코드에서 검증된 연합뉴스 전용 다운로드 헬퍼 함수"""
        if not url: return None
        try:
            if url.startswith('//'): url = 'https:' + url
            
            # BaseScraper의 파일 이름 생성 함수 사용
            # 확장자는 여기서 결정하므로 임시로 'tmp' 전달
            base_filename = self._generate_filename(file_prefix, 0, 'tmp').rsplit('_', 2)[0]

            if media_type == 'image':
                response = self.session.get(url, stream=True, timeout=15)
                response.raise_for_status()
                content_type = response.headers.get('content-type', '').lower()
                ext = 'jpg'
                if 'png' in content_type: ext = 'png'
                
                filename = f"{base_filename}.{ext}"
                with open(filename, 'wb') as f: f.write(response.content)

                if self._is_valid_file(filename, min_size=5 * 1024):
                    logger.info(f"    - 이미지 다운로드 성공: {filename}")
                    return filename
                else:
                    os.remove(filename); return None
            
            elif media_type == 'video':
                filename_template = f"{base_filename}.%(ext)s"
                ydl_opts = {'outtmpl': filename_template, 'format': 'best[height<=720]/best', 'quiet': True, 'no_warnings': True}
                
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    downloaded_file = ydl.prepare_filename(info)

                if self._is_valid_file(downloaded_file, min_size=100 * 1024):
                    logger.info(f"    - 비디오 다운로드 성공: {downloaded_file}")
                    return downloaded_file
                else:
                    logger.warning(f"    - 다운로드된 비디오 파일이 없거나 너무 작습니다.")
                    return None

        except Exception as e:
            logger.warning(f"    - 연합뉴스 {media_type} 다운로드 실패 ({url}): {e}")
            return None