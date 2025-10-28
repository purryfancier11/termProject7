import logging
import re
from bs4 import BeautifulSoup
from typing import List, Dict
from urllib.parse import urljoin
from models import ArticleData
from .base_scraper import BaseScraper
import yt_dlp

# 로거 설정
logger = logging.getLogger(__name__)

class YtnScraper(BaseScraper):
    """YTN 뉴스 스크레이퍼"""
    
    def __init__(self):
        super().__init__()
        self.base_url = 'https://www.ytn.co.kr'
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })

    def get_article_list(self, max_articles: int = 10) -> List[Dict[str, str]]:
        """YTN 메인 페이지에서 최신 뉴스 목록 수집 (검색 기반)"""
        return self.search_articles(query="최신", max_articles=max_articles)

    def search_articles(self, query: str, start_date: str = None, 
                        end_date: str = None, max_articles: int = 20) -> List[Dict[str, str]]:
        """YTN 뉴스 검색 기능 (날짜 필터 추가)"""
        logger.info(f"YTN 검색 시작 - 키워드: '{query}', 기간: {start_date}~{end_date}")
        
        search_url = f"{self.base_url}/search/index.php"
        
        params = {'q': query}
        
        if start_date and end_date:
            try:
                sdate_formatted = f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:]}"
                edate_formatted = f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:]}"
                
                params['sdate'] = sdate_formatted
                params['edate'] = edate_formatted
                params['sort'] = '1'
                logger.info(f"YTN 날짜 필터 적용: {sdate_formatted} ~ {edate_formatted}")
            except Exception:
                logger.warning("YTN 날짜 형식 변환에 실패하여 날짜 필터를 적용하지 않습니다.")

        try:
            response = self.session.get(search_url, params=params, timeout=15)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, 'html.parser')
            
            news_items = soup.find_all('div', class_='search_news_list')
            articles = []
            seen_titles = set()

            for item in news_items:
                if len(articles) >= max_articles:
                    break
                
                link_tag = item.find('a')
                if not link_tag or not link_tag.has_attr('href'):
                    continue
                
                url = link_tag['href']
                
                title_tag = item.find('div', class_='tit')
                title = title_tag.get_text(strip=True) if title_tag else "제목 없음"
                
                # 빈껍데기 필터링
                skip_keywords = [
                    '뉴스 예고', '오늘의', '예고', '속보입니다',
                    '뉴스특보', '뉴스와이드', '생생경제', '더뉴스',
                    '앵커브리핑', '오늘의 날씨', '뉴스TOP10'
                ]
                
                if any(keyword in title for keyword in skip_keywords):
                    logger.info(f"YTN 빈껍데기 기사 제외: {title}")
                    continue
                
                # 중복 체크
                normalized_title = re.sub(r'[\s\[\]【】\(\)]+', '', title)
                
                if normalized_title in seen_titles:
                    logger.info(f"YTN 중복 기사 제외: {title[:40]}...")
                    continue
                
                if len(normalized_title) < 10:
                    logger.info(f"YTN 제목 너무 짧음: {title}")
                    continue
                
                seen_titles.add(normalized_title)
                
                # 날짜 처리
                date_tag = item.find('div', class_='date')
                date_str = date_tag.get_text(strip=True) if date_tag else ""
                
                formatted_date = "날짜 정보 없음"
                if date_str:
                    match = re.search(r'(\d{4}-\d{2}-\d{2})', date_str)
                    if match:
                        formatted_date = match.group(1).replace('-', '.')

                thumb_tag = item.find('img')
                thumbnail_url = thumb_tag['src'] if thumb_tag and 'src' in thumb_tag.attrs else None

                articles.append({
                    'url': url,
                    'title': title,
                    'date': formatted_date,
                    'thumbnail_url': thumbnail_url
                })

            logger.info(f"✅ YTN 검색 결과: {len(articles)}개 발견 (중복 제거 후)")
            return articles

        except Exception as e:
            logger.error(f"❌ YTN 검색 실패: {e}")
            return []

    def scrape_article_content(self, url: str, thumbnail_url: str = None, enable_whisper: bool = True) -> ArticleData:
        """YTN 기사 본문, 이미지, 비디오 스크래핑"""
        logger.info(f"YTN 기사 스크래핑 시작: {url}")
        
        image_paths = []
        video_paths = []
        
        try:
            response = self.session.get(url, timeout=15)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, 'html.parser')

            # ⭐⭐⭐ 제목 추출 로직 개선 ⭐⭐⭐
            title_selectors = [
                'meta[property="og:title"]',
                '.article_tit',
                '.title-text',
                'h2.title',
                'h1.headline',
                '.news_title',
                'article h1',
                '.view_title'
            ]

            title = "제목 없음"
            for selector in title_selectors:
                title_tag = soup.select_one(selector)
                if title_tag:
                    if title_tag.name == 'meta':
                        title = title_tag.get('content', '').strip()
                    else:
                        title = title_tag.get_text(strip=True)
                    
                    if title and len(title) > 5:
                        break

            # 여전히 실패하면 본문에서 추출 시도
            if title == "제목 없음" or len(title) < 5:
                try:
                    body_text = soup.get_text()
                    lines = [line.strip() for line in body_text.split('\n') if line.strip()]
                    
                    for line in lines[:10]:
                        if 20 <= len(line) <= 100 and not line.startswith(('YTN', 'Copyright', 'http')):
                            title = line
                            logger.info(f"YTN 제목을 본문에서 추출: {title[:30]}...")
                            break
                except:
                    pass

            if title == "제목 없음":
                logger.warning(f"YTN 제목 추출 실패: {url}")

            # 본문 추출
            content_selectors = ['#article_content', 'div.article_content', 'div#CmAdContent', 'div.content']
            content_area = None
            for selector in content_selectors:
                content_area = soup.select_one(selector)
                if content_area: 
                    break
            
            main_text = "본문을 찾을 수 없습니다."
            if content_area:
                for unwanted in content_area.select('.img-info, .figcaption, script, style, .v-wrap, .h-wrap, .reporter_info, .copyright'):
                    unwanted.decompose()
                main_text = content_area.get_text(separator='\n', strip=True)

            # ⭐⭐⭐ 1. 썸네일 다운로드 (수정됨) ⭐⭐⭐
            if thumbnail_url:
                try:
                    if not thumbnail_url.startswith('http'):
                        thumbnail_url = 'https:' + thumbnail_url if thumbnail_url.startswith('//') else 'https://www.ytn.co.kr' + thumbnail_url
                    
                    response_img = self.session.get(thumbnail_url, stream=True, timeout=15)
                    response_img.raise_for_status()
                    
                    filename = self._generate_filename('thumbnail', 0, 'jpg')
                    with open(filename, 'wb') as f:
                        f.write(response_img.content)
                    
                    if self._is_valid_file(filename):
                        image_paths.append(filename)
                        logger.info(f"YTN 썸네일 다운로드 성공: {filename}")
                except Exception as e:
                    logger.warning(f"YTN 썸네일 다운로드 실패: {e}")
            
            # ⭐⭐⭐ 2. 본문 이미지 다운로드 (수정됨) ⭐⭐⭐
            try:
                for i, img_tag in enumerate(soup.select('img[src*="image.ytn.co.kr"]')):
                    if len(image_paths) >= 5: 
                        break
                        
                    img_src = img_tag.get('src')
                    if img_src and not img_src.startswith('data:'):
                        try:
                            # URL 정규화
                            if not img_src.startswith('http'):
                                img_src = 'https:' + img_src if img_src.startswith('//') else 'https://www.ytn.co.kr' + img_src
                            
                            response_img = self.session.get(img_src, stream=True, timeout=15)
                            response_img.raise_for_status()
                            
                            filename = self._generate_filename('image', len(image_paths), 'jpg')
                            with open(filename, 'wb') as f:
                                f.write(response_img.content)
                            
                            if self._is_valid_file(filename):
                                image_paths.append(filename)
                                logger.info(f"YTN 이미지 다운로드 성공: {filename}")
                        except Exception as e:
                            logger.warning(f"YTN 이미지 다운로드 실패 ({img_src[:50]}): {e}")
            except Exception as e:
                logger.warning(f"YTN 이미지 수집 중 오류: {e}")

            # 3. 동영상 처리
            if enable_whisper:
                try:
                    iframe_tags = soup.select('iframe[src*="youtube.com/embed/"]')
                    for i, iframe in enumerate(iframe_tags):
                        if len(video_paths) >= 3: 
                            break

                        video_url = iframe['src']
                        if not video_url.startswith('http'): 
                            video_url = 'https:' + video_url
                        
                        try:
                            filename = self._generate_filename('video', i, 'mp4')
                            ydl_opts = {'format': 'best[height<=480]', 'outtmpl': filename, 'quiet': True, 'no_warnings': True}
                            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                                ydl.download([video_url])
                            
                            if self._is_valid_file(filename):
                                video_paths.append(filename)
                        except Exception as e:
                            logger.warning(f"YTN 유튜브 다운로드 실패: {e}")
                except Exception as e:
                    logger.warning(f"YTN 동영상 처리 중 오류: {e}")

            return ArticleData(
                url=url, 
                title=title, 
                main_text=main_text,
                image_paths=list(dict.fromkeys(image_paths)),
                video_paths=video_paths, 
                source_url=url
            )

        except Exception as e:
            logger.error(f"❌ YTN 스크래핑 실패: {e}")
            return ArticleData(url=url, title="오류", main_text=f"스크래핑 실패: {e}", source_url=url)