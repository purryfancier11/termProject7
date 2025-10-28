# --- 필요한 모듈 선언 ---
import logging
import json
from bs4 import BeautifulSoup
import requests
import os
import yt_dlp
from typing import List, Dict, Optional
from urllib.parse import urljoin, urlparse, parse_qs
import re
from models import ArticleData  # ⭐ 변경: analyzer_engine → models
from .base_scraper import BaseScraper

# --- 로거 설정 ---
logger = logging.getLogger(__name__)

class KbsScraper(BaseScraper):
    """KBS 뉴스 스크레이퍼"""
    
    def __init__(self):
        super().__init__()
        self.base_urls = {
            'main': 'https://news.kbs.co.kr/news/pc/main.do',
            'politics': 'https://news.kbs.co.kr/news/pc/list.do?SEARCH_LGE_CD=0001',
            'economy': 'https://news.kbs.co.kr/news/pc/list.do?SEARCH_LGE_CD=0002',
            'society': 'https://news.kbs.co.kr/news/pc/list.do?SEARCH_LGE_CD=0003'
        }
        # 세션 지속성을 위한 설정
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
        
        # 연결 풀 설정 (재사용으로 더 자연스럽게)
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry
        
        retry_strategy = Retry(
            total=3,
            backoff_factor=2,  # 재시도 간격 증가
            status_forcelist=[429, 500, 502, 503, 504],
        )
        
        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

        self.downloaded_video_urls = set()  # 중복 동영상 방지용

    
    def get_article_list(self, max_articles: int = 10, category: str = 'main') -> List[Dict[str, str]]:
        """KBS 뉴스 목록 수집 - 실제 API 구조 기반"""
        
        logger.info(f"KBS API 방식으로 뉴스 목록 수집 시작 (카테고리: {category})")
        
        # 실제 확인된 KBS API 엔드포인트들
        api_endpoints = [
            "https://news.kbs.co.kr/api/getFlashList",  # 속보 뉴스 (실제 확인됨)
            "https://news.kbs.co.kr/api/getNewsList",   # 일반 뉴스 목록 (추정)
            "https://news.kbs.co.kr/api/getMainNewsList"  # 메인 뉴스 (추정)
        ]
        
        # 실제 확인된 파라미터 구조 반영
        base_params = {
            'directYn': 'Y',
            'expMainYn': 'Y', 
            'delYn': 'N'
        }
        
        # 카테고리별 추가 파라미터 (실제 네트워크 분석 결과 반영 필요)
        if category != 'main':
            category_codes = {
                'politics': '0001',
                'economy': '0002', 
                'society': '0003',
                'international': '0004'
            }
            base_params['SEARCH_LGE_CD'] = category_codes.get(category, '0001')
        
        # 실제 KBS 사이트와 동일한 헤더 설정
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'application/json, text/javascript, */*; q=0.01',
            'Accept-Language': 'ko-KR,ko;q=0.9,en;q=0.8',
            'Referer': 'https://news.kbs.co.kr/news/mobile/program/program.do?bcd=0001',
            'X-Requested-With': 'XMLHttpRequest'
        }
        
        # 여러 API 엔드포인트 시도
        for api_url in api_endpoints:
            try:
                logger.info(f"API 호출 시도: {api_url}")
                
                response = self.session.get(
                    api_url,
                    params=base_params,
                    headers=headers,
                    timeout=15
                )
                
                logger.info(f"API 응답: {response.status_code}, 크기: {len(response.text)} bytes")
                
                if response.status_code == 200:
                    try:
                        data = response.json()
                        
                        # 실제 응답 구조에 따른 파싱 (첫 번째 문서 기준)
                        if isinstance(data, list) and len(data) > 0:
                            # 직접 배열 형태 (속보 뉴스 형태)
                            articles = self._parse_flash_news(data, max_articles)
                            if articles:
                                logger.info(f"✅ 속보 뉴스 API 성공: {len(articles)}개")
                                return articles
                        
                        elif isinstance(data, dict):
                            # KBS API 표준 응답 구조 {'success': true, 'message': '...', 'data': [...]}
                            logger.info(f"API 응답 상세: success={data.get('success')}, message='{data.get('message')}'")
                            
                            if data.get('success') and 'data' in data:
                                api_data = data['data']
                                logger.info(f"data 키 타입: {type(api_data)}, 길이: {len(api_data) if isinstance(api_data, (list, str)) else 'N/A'}")
                                
                                # data가 리스트인 경우 (뉴스 목록)
                                if isinstance(api_data, list) and len(api_data) > 0:
                                    logger.info(f"첫 번째 아이템 키들: {list(api_data[0].keys()) if isinstance(api_data[0], dict) else api_data[0]}")
                                    articles = self._parse_regular_news(api_data, max_articles)
                                    if articles:
                                        logger.info(f"✅ 일반 뉴스 API 성공: {len(articles)}개")
                                        return articles
                                
                                # data가 문자열인 경우 (날짜 등)
                                elif isinstance(api_data, str):
                                    logger.info(f"data가 문자열: {api_data}")
                            
                            else:
                                logger.warning(f"API 응답 실패: {data.get('message', '알 수 없는 오류')}")
                        
                        logger.info(f"파싱할 수 있는 뉴스 데이터 없음: {type(data)}")
                        
                    except json.JSONDecodeError as e:
                        logger.warning(f"JSON 파싱 실패: {e}")
                        continue
                else:
                    logger.warning(f"HTTP 오류: {response.status_code}")
                    
            except requests.RequestException as e:
                logger.warning(f"네트워크 오류 ({api_url}): {e}")
                continue
            except Exception as e:
                logger.warning(f"예상치 못한 오류 ({api_url}): {e}")
                continue
        
        # 모든 API 시도 실패시 대안 방식
        logger.info("모든 API 호출 실패, 대안 방식으로 전환")
        return self._fallback_scraping(max_articles, category)


    def _parse_flash_news(self, data: list, max_articles: int) -> List[Dict[str, str]]:
        """속보 뉴스 형태 파싱 (실제 확인된 구조)"""
        articles = []
        
        for item in data[:max_articles]:
            if not isinstance(item, dict):
                continue
            
            # 실제 확인된 키 이름들 사용
            title = item.get('flashEditContents', '').strip()
            url = item.get('url', '')
            
            # 제목에서 <속보> 태그 정리
            if title:
                title = title.replace('<속보>', '').strip()
                if title.startswith('>'):
                    title = title[1:].strip()
            
            if title and url and len(title) > 5:
                articles.append({
                    'url': url,
                    'title': title[:150],
                    'source_url': 'flash_api'
                })
                logger.info(f"속보 뉴스: {title[:50]}...")
        
        return articles


    def _parse_regular_news(self, data: list, max_articles: int) -> List[Dict[str, str]]:
        """일반 뉴스 형태 파싱 - KBS API 실제 구조 반영"""
        articles = []
        
        for item in data[:max_articles]:
            if not isinstance(item, dict):
                continue
            
            title = item.get('newsTitle', '').strip()
            news_code = item.get('newsCode', '')
            
            # 썸네일 이미지 URL 추출
            thumbnail_url = item.get('imgUrl') or item.get('orgImgUrl')
            
            # ⭐⭐⭐ 날짜 추출 ⭐⭐⭐
            date_str = item.get('serviceTime', '') or item.get('service_time', '')
            formatted_date = "날짜 정보 없음"
            if date_str and len(date_str) >= 8:
                formatted_date = f"{date_str[:4]}.{date_str[4:6]}.{date_str[6:8]}"
            
            if title and news_code and len(title) > 5:
                url = f"https://news.kbs.co.kr/news/view.do?ncd={news_code}"
                
                import re
                title = re.sub(r'<[^>]+>', '', title)
                title = title.strip()
                
                article_info = {
                    'url': url,
                    'title': title[:150],
                    'source_url': 'kbs_api',
                    'date': formatted_date  # ⭐ 날짜 추가
                }
                
                if thumbnail_url:
                    article_info['thumbnail_url'] = thumbnail_url
                
                articles.append(article_info)
                logger.info(f"KBS API 뉴스: {title[:50]}...")
        
        logger.info(f"총 {len(articles)}개 뉴스 파싱 완료")
        return articles


    def _fallback_scraping(self, max_articles: int, category: str) -> List[Dict[str, str]]:
        """API 실패시 대안 스크래핑 방식"""
        logger.info("대안 스크래핑 방식 시작...")
        
        # RSS 피드 시도
        try:
            rss_urls = [
                'https://world.kbs.co.kr/service/news_rss.htm?lang=k',
                'https://news.kbs.co.kr/rss/news.rss'
            ]
            
            for rss_url in rss_urls:
                try:
                    logger.info(f"RSS 피드 시도: {rss_url}")
                    response = self.session.get(rss_url, timeout=10)
                    
                    if response.status_code == 200:
                        from xml.etree import ElementTree as ET
                        root = ET.fromstring(response.text)
                        
                        articles = []
                        for item in root.findall('.//item')[:max_articles]:
                            title_elem = item.find('title')
                            link_elem = item.find('link')
                            
                            if title_elem is not None and link_elem is not None:
                                title = title_elem.text
                                link = link_elem.text
                                
                                if title and link and len(title) > 10:
                                    articles.append({
                                        'url': link,
                                        'title': title[:150],
                                        'source_url': f'rss_feed_{rss_url}'
                                    })
                        
                        if articles:
                            logger.info(f"RSS 피드 성공: {len(articles)}개 기사")
                            return articles
                            
                except Exception as e:
                    logger.warning(f"RSS 피드 실패 ({rss_url}): {e}")
                    continue
        
        except Exception as e:
            logger.error(f"RSS 피드 처리 중 오류: {e}")
        
        # 최후 수단: 간단한 HTML 스크래핑
        logger.info("최후 수단으로 HTML 스크래핑 시도...")
        return self._simple_html_scraping(max_articles, category)


    def _simple_html_scraping(self, max_articles: int, category: str) -> List[Dict[str, str]]:
        """간단한 HTML 스크래핑 (최후 수단)"""
        test_urls = [
            'https://news.kbs.co.kr/',
            'https://news.kbs.co.kr/news/list.do?icd=19588',  # 정치
            'https://news.kbs.co.kr/news/list.do?icd=19589',  # 경제
        ]
        
        for url in test_urls:
            try:
                logger.info(f"HTML 스크래핑 시도: {url}")
                response = self.session.get(url, timeout=15)
                
                if response.status_code != 200:
                    continue
                    
                soup = BeautifulSoup(response.text, 'html.parser')
                articles = []
                
                # 다양한 링크 패턴 시도
                link_patterns = [
                    'a[href*="view.do"]',
                    'a[href*="/news/"]',
                    'a[href*="ncd="]'
                ]
                
                for pattern in link_patterns:
                    links = soup.select(pattern)
                    
                    for link in links[:max_articles]:
                        href = link.get('href', '')
                        title = link.get_text(strip=True)
                        
                        if not title or len(title) < 10:
                            continue
                        
                        if href.startswith('/'):
                            full_url = 'https://news.kbs.co.kr' + href
                        else:
                            full_url = href
                        
                        if 'kbs.co.kr' in full_url:
                            articles.append({
                                'url': full_url,
                                'title': title[:150],
                                'source_url': url
                            })
                    
                    if articles:
                        logger.info(f"HTML 스크래핑 성공: {len(articles)}개 기사")
                        return articles[:max_articles]
            
            except Exception as e:
                logger.warning(f"HTML 스크래핑 실패 ({url}): {e}")
                continue
        
        logger.warning("모든 방법 실패")
        return []


    def search_articles(self,
                        query: str = None,
                        start_date: str = None,
                        end_date: str = None,
                        max_articles: int = 20) -> List[Dict[str, str]]:
        """KBS 추천 검색 API - 헤더 추가 및 날짜 형식 수정"""
        
        # 날짜 자동 설정
        from datetime import datetime, timedelta
        
        if not start_date:
            one_month_ago = datetime.now() - timedelta(days=30)
            start_date = one_month_ago.strftime("%Y%m%d")
        
        if not end_date:
            end_date = datetime.now().strftime("%Y%m%d")
        
        logger.info(f"KBS 검색 - 키워드: '{query}', 기간: {start_date}~{end_date}")
        
        api_url = "https://reco.kbs.co.kr/v2/search"
        
        params = {
            'target': 'newstotal',
            'keyword': query if query else '',
            'page': 1,
            'page_size': max_articles,
            'sort_option': 'date',
            'searchfield': 'all',  # 실험 결과, 있어도 문제 없으므로 유지
            'sdate': start_date,   # 실험 결과, YYYYMMDD 형식이 문제 없으므로 그대로 사용
            'edate': end_date
        }
        
        # ⭐⭐⭐ 바로 이 부분이 핵심 수정 사항입니다! ⭐⭐⭐
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Referer': 'https://news.kbs.co.kr/news/pc/search/search.do'
        }
        
        logger.info(f"API 파라미터: {params}")
        
        try:
            # ⭐⭐⭐ self.session.get() 호출 시 headers=headers 를 추가합니다. ⭐⭐⭐
            response = self.session.get(api_url, params=params, headers=headers, timeout=20)
            response.raise_for_status()
            
            data = response.json()
            
            if data.get('status') == 200 and 'data' in data:
                search_results = data['data']
                logger.info(f"✅ {len(search_results)}개 기사 발견")
                
                seen_urls = set()
                articles = []
                
                for item in search_results:
                    url = item.get('target_url')
                    
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    
                    # ⭐⭐⭐ 날짜 처리 로직 추가 ⭐⭐⭐
                    date_str = item.get('service_time', '')  # "20251010154418" 형식
                    formatted_date = "날짜 정보 없음"
                    if date_str and len(date_str) >= 8:
                        # YYYYMMDDHHMMSS → YYYY.MM.DD 변환
                        formatted_date = f"{date_str[:4]}.{date_str[4:6]}.{date_str[6:8]}"
                    
                    articles.append({
                        'url': url,
                        'title': item.get('title'),
                        'thumbnail_url': item.get('image_w'),
                        'source_url': 'reco_api',
                        'date': formatted_date  # ⭐ 여기가 핵심!
                    })
                
                return articles
            else:
                logger.error(f"API 오류: {data.get('reason')}")
                return []
        
        except Exception as e:
            logger.error(f"검색 실패: {e}")
            return []
        

      # ⭐⭐⭐ 이 함수가 누락되어 있었습니다. 꼭 추가해야 합니다. ⭐⭐⭐
    def scrape_article_content(self, url: str, thumbnail_url: str = None, enable_whisper: bool = True) -> ArticleData:
        logger.info(f"KBS 기사 본문 스크래핑 시작: {url}")
        self._enable_whisper = enable_whisper
        try:
            response = self.session.get(url, timeout=15)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, 'html.parser')

            title_element = soup.select_one('h4.headline-title, meta[property="og:title"]')
            title = "제목 없음"
            if title_element:
                title = title_element.get_text(strip=True) if hasattr(title_element, 'name') and title_element.name != 'meta' else title_element['content']

            content_element = soup.select_one('div.detail-body#cont_newstext')
            main_text = "본문을 찾을 수 없습니다."
            if content_element:
                for unwanted in content_element.select('.artical-btm, script, style, .tag-bottom, .ad_box'):
                    unwanted.decompose()
                main_text = content_element.get_text(separator='\n', strip=True)
            
            video_paths, image_paths = [], []
            if thumbnail_url:
                pass # 썸네일 다운로드 로직

            if self._enable_whisper:
                for iframe in soup.select('iframe[src*="youtube.com"]'):
                    try:
                        video_url = iframe['src']
                        filename = self._generate_filename('video', len(video_paths), 'mp4')
                        ydl_opts = {'format': 'best[height<=480]', 'outtmpl': filename, 'quiet': True}
                        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                            ydl.download([video_url])
                        if os.path.exists(filename): video_paths.append(filename)
                    except Exception as e:
                        logger.warning(f"KBS 유튜브 다운로드 실패: {e}")

            logger.info(f"✅ KBS 본문 추출 성공 - 제목: {title[:30]}..., 본문 길이: {len(main_text)}자")
            return ArticleData(url=url, title=title, main_text=main_text, video_paths=video_paths, image_paths=image_paths)
        except Exception as e:
            logger.error(f"❌ KBS 본문 스크래핑 실패: {e}")
            return ArticleData(url=url, title="오류", main_text=f"스크래핑 실패: {e}")


    def debug_kbs_api(self):
        """KBS API 구조 디버깅 (개발자 도구 Network 탭 참조용)"""
        logger.info("=== KBS API 구조 디버깅 ===")
        logger.info("다음 단계로 진행하세요:")
        logger.info("1. Chrome에서 https://news.kbs.co.kr/ 접속")
        logger.info("2. F12 키로 개발자 도구 열기")  
        logger.info("3. Network 탭 클릭")
        logger.info("4. 페이지 새로고침 (F5)")
        logger.info("5. 'getNewsList' 또는 'news' 관련 요청 찾기")
        logger.info("6. 해당 요청의 URL, 파라미터, 응답 구조 확인")
        logger.info("7. 이 정보를 바탕으로 위 코드의 파라미터와 파싱 로직 수정")
        
        # 테스트 API 호출
        api_url = "https://news.kbs.co.kr/api/getFlashList"
        test_params = {
            'directYn': 'Y',
            'expMainYn': 'Y',
            'delYn': 'N'
        }
        
        try:
            response = self.session.get(api_url, params=test_params, timeout=10)
            logger.info(f"테스트 API 호출 결과: {response.status_code}")
            logger.info(f"응답 헤더: {dict(response.headers)}")
            logger.info(f"응답 내용 (처음 1000자): {response.text[:1000]}")
        except Exception as e:
            logger.info(f"테스트 API 호출 실패: {e}")

    def debug_kbs_page(self, url: str = None):
        """KBS 페이지 구조 상세 디버깅"""
        if not url:
            url = "https://news.kbs.co.kr/news/pc/main.do"
        
        logger.info(f"=== KBS 페이지 구조 디버깅: {url} ===")
        
        try:
            response = self.session.get(url, timeout=20)
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # 1. 기본 정보
            logger.info(f"응답 코드: {response.status_code}")
            logger.info(f"페이지 제목: {soup.find('title').get_text() if soup.find('title') else 'None'}")
            
            # 2. 모든 링크 분석
            all_links = soup.find_all('a', href=True)
            logger.info(f"전체 링크 수: {len(all_links)}")
            
            # 3. view.do 패턴 분석
            view_links = [l for l in all_links if 'view.do' in l.get('href', '')]
            logger.info(f"view.do 포함 링크: {len(view_links)}개")
            
            for i, link in enumerate(view_links[:5]):  # 처음 5개만
                logger.info(f"  view.do 링크 {i+1}: {link.get('href')}")
                logger.info(f"    텍스트: {link.get_text(strip=True)[:50]}...")
                logger.info(f"    클래스: {link.get('class', [])}")
            
            # 4. 주요 컨테이너 분석
            containers = soup.find_all(['div', 'section', 'article'], class_=True)
            news_containers = [c for c in containers 
                            if any(word in ' '.join(c.get('class', [])).lower() 
                                    for word in ['news', 'article', 'story', 'headline', 'main'])]
            
            logger.info(f"뉴스 관련 컨테이너: {len(news_containers)}개")
            for i, container in enumerate(news_containers[:3]):
                logger.info(f"  컨테이너 {i+1}: {container.name}, 클래스: {container.get('class')}")
                inner_links = container.find_all('a', href=True)
                logger.info(f"    내부 링크 수: {len(inner_links)}")
            
        except Exception as e:
            logger.error(f"디버깅 실패: {e}")
    

    def debug_search_page(self, query: str):
        """검색 페이지 구조 분석"""
        search_url = f"https://news.kbs.co.kr/news/pc/search/search.do?query={query}"
        
        try:
            response = self.session.get(search_url, timeout=15)
            logger.info(f"검색 URL: {search_url}")
            logger.info(f"응답 코드: {response.status_code}")
            
            if response.status_code == 200:
                soup = BeautifulSoup(response.text, 'html.parser')
                
                # 페이지 제목
                logger.info(f"페이지 제목: {soup.find('title').get_text() if soup.find('title') else 'None'}")
                
                # 모든 링크 출력
                all_links = soup.find_all('a', href=True)
                logger.info(f"전체 링크 수: {len(all_links)}")
                
                # view.do 포함 링크
                view_links = [l for l in all_links if 'view.do' in l.get('href', '')]
                logger.info(f"view.do 링크 수: {len(view_links)}")
                
                for i, link in enumerate(view_links[:5]):
                    logger.info(f"  링크 {i+1}: {link.get('href')}")
                    logger.info(f"    제목: {link.get_text(strip=True)[:50]}")
        
        except Exception as e:
            logger.error(f"디버깅 실패: {e}")


    def _extract_title_from_link(self, link) -> str:
        """링크에서 제목 추출"""
        # 다양한 방법으로 제목 추출 시도
        title_selectors = [
            'p.title',           # KBS 메인 페이지
            '.news-title',       # 뉴스 제목 클래스
            '.title',           # 일반 제목 클래스
            'h3', 'h4', 'h5'    # 헤딩 태그들
        ]
        
        for selector in title_selectors:
            title_elem = link.select_one(selector)
            if title_elem:
                title = title_elem.get_text(strip=True)
                if title and len(title) > 5:
                    return title
        
        # 링크 텍스트 자체를 제목으로 사용
        title = link.get_text(strip=True)
    
    
        
        

    def _clean_text(self, text: str) -> str:
        """텍스트 정리"""
        if not text:
            return ""
        
        # 여러 줄바꿈을 하나로
        import re
        text = re.sub(r'\n\s*\n', '\n\n', text)
        
        # 앞뒤 공백 제거
        text = text.strip()
        
        return text
    

    


    def _download_images(self, soup, base_url: str) -> List[str]:
        """이미지 다운로드"""
        image_selectors = [
            '#cont_newstext img',
            '.news-content img',
            '.article-body img'
        ]
        
        all_images = []
        for selector in image_selectors:
            all_images.extend(soup.select(selector))
        
        return self._download_media(all_images, 'src', base_url, 'image')
    

    def _is_video_duplicate(self, video_url: str) -> bool:
        """동영상 URL 중복 체크 및 기록"""
        import hashlib
        url_hash = hashlib.md5(video_url.encode()).hexdigest()
        
        if url_hash in self.downloaded_video_urls:
            logger.info(f"중복 동영상 건너뛰기: {video_url[:50]}...")
            return True
        
        self.downloaded_video_urls.add(url_hash)
        return False



    def _download_videos(self, soup) -> List[str]:
        """동영상 다운로드 - 균형잡힌 접근"""
        paths = []
        
        # 1. HTML5 video 태그 (KBS 자체 호스팅)
        video_tags = soup.select('video source[src], video[src]')
        for i, tag in enumerate(video_tags):
            if len(paths) >= 3:
                break
            
            src = tag.get('src') or (tag.parent.get('src') if tag.parent else None)
            
            # 동영상 파일인지 확인 (확장자 체크)
            if src and src.startswith('http'):
                if self._is_video_duplicate(src):
                    continue

                video_extensions = ['.mp4', '.webm', '.ogg', '.avi', '.mov', '.flv', '.mkv']
                if any(ext in src.lower() for ext in video_extensions):
                    try:
                        logger.info(f"직접 동영상 다운로드 시도: {src[:100]}...")
                        filename = self._generate_filename('video', len(paths), 'mp4')
                        
                        # yt-dlp 사용 (Gemini가 맞음 - 직접 링크도 처리 가능)
                        ydl_opts = {
                            'format': 'best',
                            'outtmpl': filename,
                            'quiet': True,
                            'no_warnings': True
                        }
                        
                        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                            ydl.download([src])
                        
                        if os.path.exists(filename) and os.path.getsize(filename) > 1024:
                            paths.append(filename)
                            logger.info(f"동영상 다운로드 완료: {filename}")
                            
                    except Exception as e:
                        logger.error(f"동영상 다운로드 실패: {src[:50]}..., {e}")
        
        # 2. iframe 임베드 (YouTube/Vimeo 등)
        iframe_tags = soup.select('iframe[src]')
        for i, tag in enumerate(iframe_tags):
            if len(paths) >= 3:
                break
            
            src = tag.get('src')
            if src and self._is_video_duplicate(src):
                continue
            
            # 동영상 플랫폼인지 확인
            video_platforms = ['youtube.com', 'youtu.be', 'vimeo.com', 'dailymotion.com']
            if src and any(platform in src for platform in video_platforms):
                try:
                    filename = self._generate_filename('video', len(paths), 'mp4')
                    
                    ydl_opts = {
                        'format': 'best[height<=480]/best',
                        'outtmpl': filename,
                        'quiet': True,
                        'no_warnings': True
                    }
                    
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        ydl.download([src])
                    
                    if os.path.exists(filename) and os.path.getsize(filename) > 1024:
                        paths.append(filename)
                        logger.info(f"임베드 동영상 다운로드 완료: {filename}")
                        
                except Exception as e:
                    logger.error(f"임베드 다운로드 실패: {src[:50]}..., {e}")
        
        return paths
    

    
    
    def _download_media(self, tags, attr: str, base_url: str, media_type: str) -> List[str]:
        """미디어 파일 다운로드 - 개선된 버전"""
        paths = []
        
        for i, tag in enumerate(tags):
            if len(paths) >= 5:  # 최대 5개 파일로 제한
                break
                
            media_url = tag.get(attr)
            if not media_url:
                continue
            
            # 데이터 URL이나 작은 이미지 건너뛰기
            if (media_url.startswith('data:') or 
                'pixel' in media_url.lower() or 
                'spacer' in media_url.lower()):
                continue
                
            full_media_url = urljoin(base_url, media_url)
            
            try:
                response = self.session.get(full_media_url, stream=True, timeout=15)
                response.raise_for_status()
                
                # 콘텐츠 타입 및 크기 확인
                content_type = response.headers.get('content-type', '').lower()
                content_length = int(response.headers.get('content-length', 0))
                
                if media_type == 'image':
                    if not content_type.startswith('image/'):
                        logger.warning(f"이미지가 아닌 콘텐츠: {content_type}")
                        continue
                    
                    if content_length > 0 and content_length < 1000:  # 1KB 미만 건너뛰기
                        logger.warning(f"파일이 너무 작음: {content_length} bytes")
                        continue
                
                # 파일 확장자 결정
                ext = self._get_file_extension(full_media_url, content_type, media_type)
                filename = self._generate_filename(media_type, i, ext)
                
                # 파일 다운로드
                with open(filename, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                
                # 파일 크기 재확인
                file_size = os.path.getsize(filename)
                if file_size > 500:  # 500바이트보다 큰 파일만
                    paths.append(filename)
                    logger.info(f"다운로드 완료: {filename} ({file_size} bytes)")
                else:
                    os.remove(filename)
                    logger.warning(f"파일이 너무 작아서 삭제: {filename} ({file_size} bytes)")
                    
            except requests.RequestException as e:
                logger.error(f"미디어 다운로드 네트워크 오류: {full_media_url}, {e}")
            except Exception as e:
                logger.error(f"미디어 다운로드 실패: {full_media_url}, {e}")
                
        return paths
    
    def _download_youtube_videos(self, tags, attr: str) -> List[str]:
        """YouTube 동영상 다운로드 - 개선된 버전"""
        paths = []
        
        for i, tag in enumerate(tags):
            if len(paths) >= 3:  # 최대 3개 동영상으로 제한
                break
                
            video_url = tag.get(attr)
            if not video_url:
                continue
            
            # YouTube URL 정리
            if not ('youtube.com' in video_url or 'youtu.be' in video_url):
                continue
                
            try:
                filename = self._generate_filename('video', i, 'mp4')
                
                ydl_opts = {
                    'format': 'best[height<=480]/best',  # 480p 이하로 제한 (용량 절약)
                    'outtmpl': filename,
                    'quiet': True,
                    'no_warnings': True,
                    'extract_flat': False,
                    'writesubtitles': False,
                    'writeautomaticsub': False,
                }
                
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(video_url, download=True)
                    
                    if os.path.exists(filename):
                        file_size = os.path.getsize(filename)
                        if file_size > 1024:  # 1KB보다 큰 파일만
                            paths.append(filename)
                            logger.info(f"동영상 다운로드 완료: {filename} ({file_size} bytes)")
                        else:
                            os.remove(filename)
                            logger.warning(f"동영상 파일이 너무 작아서 삭제: {filename}")
                        
            except Exception as e:
                logger.error(f"YouTube 다운로드 실패: {video_url}, {e}")
                
        return paths
    
    

