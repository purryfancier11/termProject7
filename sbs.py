# --- 필요한 모듈 선언 ---
import logging
import json
import re
import os
from bs4 import BeautifulSoup
from typing import List, Dict
from urllib.parse import urljoin 
from models import ArticleData
from .base_scraper import BaseScraper
import yt_dlp # ⭐ yt_dlp import 추가

# --- 로거 설정 ---
logger = logging.getLogger(__name__)

class SbsScraper(BaseScraper):
    """SBS 뉴스 스크레이퍼"""
    
    def __init__(self):
        super().__init__()
        self.base_url = 'https://news.sbs.co.kr'
        # 헤더 추가 (이전 최종본 기준)
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/5.0'
        })
    
    def get_article_list(self, max_articles: int = 10) -> List[Dict[str, str]]:
        """SBS 메인 페이지에서 최신 뉴스 목록 수집 (제공된 코드와 동일)"""
        logger.info(f"SBS 최신 뉴스 {max_articles}개 수집 시작")
        
        try:
            main_url = 'https://news.sbs.co.kr/news/newsMain.do'
            response = self.session.get(main_url, timeout=15)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.text, 'html.parser')
            news_links = soup.select('a[href*="endPage.do?news_id="]')
            
            articles = []
            seen_ids = set()
            seen_titles = set()  # ⭐ 제목 중복 체크 추가
            
            for link in news_links:
                if len(articles) >= max_articles:
                    break
                
                href = link.get('href', '')
                if not href:
                    continue
                
                match = re.search(r'news_id=([^&]+)', href)
                if not match:
                    continue
                
                news_id = match.group(1)
                
                if news_id in seen_ids:
                    continue
                seen_ids.add(news_id)
                
                full_url = urljoin(self.base_url, href)
                title = link.get_text(strip=True)
                
                # ⭐⭐⭐ 중복/빈껍데기 체크 ⭐⭐⭐
                normalized_title = re.sub(r'[\s\[\]【】\(\)]+', '', title)
                
                skip_keywords = ['뉴스 예고', '오늘의', '예고']
                if any(keyword in title for keyword in skip_keywords):
                    continue
                
                if normalized_title in seen_titles or len(normalized_title) < 10:
                    continue
                
                seen_titles.add(normalized_title)
                
                articles.append({
                    'url': full_url,
                    'title': title,
                })
            
            logger.info(f"✅ SBS 최신 뉴스 {len(articles)}개 수집 완료")
            return articles
            
        except Exception as e:
            logger.error(f"SBS 뉴스 목록 수집 실패: {e}")
            return []
    
    def search_articles(self, query: str = None, start_date: str = None, 
                        end_date: str = None, max_articles: int = 20) -> List[Dict[str, str]]:
        """SBS 뉴스 검색 - 날짜 필터 지원 (제공된 코드와 동일, 일부 정리)"""
    
        if not query:
            logger.warning("검색어가 없습니다.")
            return []
        
        from datetime import datetime, timedelta
        
        if not start_date:
            start_date = (datetime.now() - timedelta(days=30)).strftime("%Y%m%d")
        if not end_date:
            end_date = datetime.now().strftime("%Y%m%d")
        
        logger.info(f"SBS 검색 시작 - 키워드: '{query}', 기간: {start_date}~{end_date}")
        
        api_url = "https://searchapi.news.sbs.co.kr/search/news"
        
        params = {
            'query': query,
            'collection': 'news_sbs',
            'offset': 0,
            'limit': max_articles,
            'sort': 'date',
            'sdate': start_date, 
            'edate': end_date 
        }
        
        # 헤더는 세션에 이미 설정되어 있으므로 제거 (init에서 설정)
        
        try:
            response = self.session.get(api_url, params=params, timeout=15)
            response.raise_for_status()
            
            data = response.json()
            articles = []
            
            # ⭐⭐⭐ 여기를 수정하세요 ⭐⭐⭐
            for item in data.get('news_sbs', []):
                title = item.get('TITLE', '').replace("<!HS>", "").replace("<!HE>", "")
                
                # ⭐ 빈껍데기 필터링 추가
                skip_keywords = [
                    '뉴스 예고', '오늘의', '예고', '속보입니다', 
                    '뉴스룸', '모닝와이드', '8시 뉴스'
                ]
                
                if any(keyword in title for keyword in skip_keywords):
                    logger.info(f"빈껍데기 기사 제외: {title}")
                    continue
                
                # 제목이 너무 짧으면 제외
                if len(title) < 10:
                    logger.info(f"제목이 너무 짧아 제외: {title}")
                    continue
                
                articles.append({
                    'url': f"https://news.sbs.co.kr/news/endPage.do?news_id={item.get('DOCID')}",
                    'title': title,
                    'thumbnail_url': item.get('IMAGE', ''),
                    'date': item.get('DATE', '')
                })
            
            logger.info(f"✅ SBS 검색 결과: {len(articles)}개 발견")
            return articles
            
        except Exception as e:
            logger.error(f"❌ SBS 검색 실패: {e}")
            return []

    def _download_media(self, url: str, file_prefix: str, file_index: int, media_type: str = 'image') -> str:
        """
        [신규 추가] 공용 미디어(이미지/비디오) 다운로더 (제공된 코드와 동일)
        """
        try:
            if not url.startswith('http'):
                url = 'https:' + url if url.startswith('//') else urljoin(self.base_url, url)
            
            response = self.session.get(url, stream=True, timeout=30) 
            response.raise_for_status()

            content_type = response.headers.get('content-type', '')
            ext = self._get_file_extension(url, content_type, media_type)
            filename = self._generate_filename(file_prefix, file_index, ext)
            
            with open(filename, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            
            min_size = 10 * 1024 
            if os.path.getsize(filename) > min_size:
                logger.info(f"✅ SBS {media_type} 다운로드: {filename}")
                return filename
            else:
                os.remove(filename)
                logger.warning(f"파일이 너무 작아 삭제 ({min_size}B 이하): {url}")
                return None
        except Exception as e:
            logger.error(f"SBS 미디어 다운로드 실패 ({url}): {e}")
            return None

    # ##################################################################
    # ### ⭐⭐⭐ 이 아래 부분이 수정된 함수입니다 ⭐⭐⭐ ###
    # ##################################################################

    def scrape_article_content(self, url: str, thumbnail_url: str = None, enable_whisper: bool = True) -> ArticleData:
        """
        [수정] SBS 기사 본문 스크래핑 - HTML 파싱 + 미디어 다운로드 (Whisper 처리는 제외)
        """
        logger.info(f"SBS 기사 스크래핑 (HTML 파싱/미디어 포함): {url}")

        self._enable_whisper = enable_whisper
        
        # --- 변수 초기화 ---
        image_paths = []
        video_paths = []
        main_text = '본문 없음'
        title = '제목 없음'
        # whisper_transcript = ""  <--- [제거]

        # 1. 썸네일 다운로드 (제공된 썸네일 URL이 있는 경우)
        if thumbnail_url:
            thumb_path = self._download_media(thumbnail_url, 'thumbnail', 0, 'image')
            if thumb_path:
                image_paths.append(thumb_path)
        
        try:
            response = self.session.get(url, timeout=15)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, 'html.parser')

            # 2. 제목 추출 (제공된 코드와 동일)
            title_selectors = [
                'h1.news_end_title', 'h1.fn_title', 'h1.cn_title', 
                'div.vdp_pl_title_w .title', 'h1#vm_title', 'h1#sub_title_0', 
                'meta[property="og:title"]'
            ]
            for selector in title_selectors:
                element = soup.select_one(selector)
                if element:
                    title = element.get('content', '').strip() if element.name == 'meta' else element.get_text(strip=True)
                    if title:
                        break
            
            # #################################################
            # ### 👇 동영상 다운로드 로직 (Whisper 처리 제외) 👇 ###
            # #################################################
            if self._enable_whisper:
                try:
                    # 'var v_info' 스크립트 블록 찾기 (SBS 비디오 플레이어 정보)
                    v_info_script = soup.find('script', string=re.compile(r'var\s+v_info\s*=\s*\{'))
                    if v_info_script:
                        script_content = v_info_script.string
                        # mp4 URL 추출 (고화질 > 일반화질 순)
                        mp4_match = re.search(r'"(mp4_url_h|mp4_url_m)"\s*:\s*"([^"]+)"', script_content)
                        
                        if mp4_match:
                            video_url = mp4_match.group(2)
                            logger.info(f"SBS 비디오 URL 발견: {video_url}")
                            
                            # 비디오 다운로드
                            video_path = self._download_media(video_url, 'video', 0, 'video')
                            
                            if video_path:
                                video_paths.append(video_path)
                                # 
                                # --- [제거] ---
                                # Whisper STT 처리 로직이 여기서 모두 제거되었습니다.
                                #
                        else:
                            logger.info("v_info 스크립트에서 mp4 URL을 찾지 못했습니다.")
                    else:
                        logger.info("SBS v_info 스크립트를 찾지 못했습니다 (비디오 기사가 아닐 수 있음)")
                except Exception as e:
                    logger.error(f"SBS 비디오 처리 중 오류: {e}") # "Whisper" 단어 제거
            # #################################################
            # ### 👆 동영상 다운로드 로직 (Whisper 처리 제외) 👆 ###
            # #################################################

            # 3. 본문 텍스트 및 이미지 추출 (제공된 코드와 동일)
            content_selectors = [
                'div.text_area', 'div.news_end_content', 
                'div.article_cont_text', 'div.vdp_pl_text_w'
            ]
            
            for selector in content_selectors:
                element = soup.select_one(selector)
                if element:
                    
                    try:
                        images = element.select('img')
                        img_count = 0
                        for img in images:
                            img_url = img.get('data-src') or img.get('src')
                            if not img_url or img_url.startswith('data:'):
                                continue

                            # ⭐⭐⭐ 여기 추가 ⭐⭐⭐
                            # 접근 금지 도메인 건너뛰기
                            if 'files.premium.sbs.co.kr' in img_url:
                                logger.warning(f"접근 금지 이미지 건너뛰기: {img_url}")
                                continue
                            # ⭐⭐⭐ 추가 끝 ⭐⭐⭐
                            
                            img_path = self._download_media(
                                img_url, 
                                'image', 
                                img_count, 
                                'image'
                            )
                            if img_path:
                                image_paths.append(img_path)
                                img_count += 1
                                
                    except Exception as e:
                        logger.error(f"SBS 본문 이미지 추출 중 오류: {e}")

                    # 4. 본문 정제 (제공된 코드와 동일)
                    unwanted_selectors = [
                        '.ad_box', '.copyright', '.reporter_w', '.news_jebo_v2', 
                        'script', 'style', '.lazy', '.video_w', '.relation_news', 
                        '.poll_w', 'figure', 'figcaption', 'a.img_w', '.end_reporter_info'
                    ]
                    for unwanted_selector in unwanted_selectors:
                        for unwanted in element.select(unwanted_selector):
                            unwanted.decompose()
                    
                    text_content = element.get_text(separator='\n', strip=True)
                    
                    if text_content:
                        main_text = text_content
                        break
            
            # 5. 최종 본문에 Whisper 결과 합치기 [제거]
            # main_text += whisper_transcript <--- [제거]

            return ArticleData(
                url=url,
                title=title,
                main_text=main_text.strip(),
                image_paths=list(dict.fromkeys(image_paths)), # 다운로드 중복 제거
                video_paths=video_paths, # 다운로드된 경로만 반환
                source_url=url
            )
            
        except Exception as e:
            logger.error(f"SBS 스크래핑 실패: {e}")
            # 실패하더라도 썸네일 등 수집된 정보는 반환
            return ArticleData(url=url, title=title or "오류", main_text=f"스크래핑 실패: {e}", 
                               source_url=url, image_paths=list(dict.fromkeys(image_paths)))

    # _fallback_html_scraping 메서드는 scrape_article_content에 통합되었으므로 삭제