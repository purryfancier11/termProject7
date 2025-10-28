import requests
from models import ArticleData  # ⭐ 이 줄 추가
from scrapers.base_scraper import BaseScraper
from bs4 import BeautifulSoup
import os
from urllib.parse import urljoin, urlparse, parse_qs
import yt_dlp
import google.generativeai as genai
import configparser
import logging
from pathlib import Path
import time
import json
from typing import List, Dict, Optional, Any
from dataclasses import dataclass
import hashlib
from datetime import datetime, timedelta
from wordcloud import WordCloud
import matplotlib.pyplot as plt
import base64
from io import BytesIO
from collections import Counter
from konlpy.tag import Okt  # 한국어 형태소 분석기
from scrapers import SCRAPER_MAP
from analytics.statistics_analyzer import StatisticsAnalyzer
from analytics.chart_generator import ChartGenerator
import re # ⭐⭐⭐ 이 줄을 추가하세요! ⭐⭐⭐
# 로깅 설정
logging.basicConfig(
    level=logging.INFO, 
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('news_analyzer.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)




class AnalysisEngine:
    """뉴스 분석 엔진 메인 클래스"""
    
    def __init__(self, media_processor):
        self.media_processor = media_processor
        self.gemini_model = None
        self.cache = {}  # 간단한 캐시
        self._initialize_gemini()

        # ⭐ 새로 추가된 부분: 통계/차트 분석기를 인스턴스 변수로 등록
        self.statistics_analyzer = StatisticsAnalyzer()
        self.chart_generator = ChartGenerator()

    def _initialize_gemini(self):
        """Gemini API 초기화 - 개선된 버전"""
        try:
            config = configparser.ConfigParser()
            config_path = Path('config.ini')
            
            if not config_path.exists():
                logger.error("config.ini 파일을 찾을 수 없습니다")
                self._create_sample_config()
                return
            
            config.read(config_path, encoding='utf-8')
            
            if not config.has_section('gemini') or not config.has_option('gemini', 'api_key'):
                logger.error("config.ini에 Gemini 설정이 없습니다")
                return
            
            api_key = config.get('gemini', 'api_key').strip()
            if not api_key or api_key == 'YOUR_GEMINI_API_KEY_HERE':
                logger.error("유효한 Gemini API 키를 설정해주세요")
                return
                
            genai.configure(api_key=api_key)
            

            # ⭐⭐⭐ 안전 필터 완전 해제 (뉴스 분석용) ⭐⭐⭐
            safety_settings = [
                {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
                
            ]

            # 모델 설정
            generation_config = {
                "temperature": 0.3,
                "top_p": 0.8,
                "top_k": 40,
                "max_output_tokens": 16384,
                "candidate_count": 1,  # 명시적으로 1개만 요청
            }
            
            self.gemini_model = genai.GenerativeModel(
                'gemini-2.5-flash',
                generation_config=generation_config,
                safety_settings=safety_settings # safety_settings 파라미터 추가!
            )
            
            logger.info("Gemini API 초기화 완료")
            
        except Exception as e:
            logger.error(f"Gemini API 초기화 실패: {e}")
    
    def _create_sample_config(self):
        """샘플 설정 파일 생성"""
        config = configparser.ConfigParser()
        config.add_section('gemini')
        config.set('gemini', 'api_key', 'YOUR_GEMINI_API_KEY_HERE')
        
        with open('config.ini', 'w', encoding='utf-8') as f:
            config.write(f)
        
        logger.info("샘플 config.ini 파일이 생성되었습니다. API 키를 설정해주세요.")

    def get_supported_outlets(self) -> List[str]:
        """지원하는 언론사 목록 반환"""
        return list(SCRAPER_MAP.keys())

    def get_latest_news_list(self, media_outlet: str, max_articles: int = 10) -> List[Dict[str, str]]:
        """최신 뉴스 목록 가져오기"""
        scraper = SCRAPER_MAP.get(media_outlet.lower())
        if not scraper:
            raise ValueError(f"지원하지 않는 언론사: {media_outlet}. 지원 언론사: {self.get_supported_outlets()}")
        
        try:
            return scraper.get_article_list(max_articles=max_articles)
        except Exception as e:
            logger.error(f"뉴스 목록 가져오기 실패: {e}")
            return []
        

    def extract_keywords_from_query(self, user_query: str) -> tuple:
        """
        자연어 질문에서 검색 키워드 추출 (개선 버전)
        
        Returns:
            (keywords: List[str], needs_grouping: bool, is_too_vague: bool)
        """
        if not self.gemini_model:
            return ([user_query.strip()], False, False)
        
        intent_check_prompt = f"""다음 사용자 질문을 분석하세요.

        사용자 질문: "{user_query}"

        **중요**: 
        - 사용자가 "중국인 관련"이라고 하면 **한국 내 중국인 이슈**에만 집중
        - "중국 경제", "중국 정치" 같은 일반 중국 뉴스는 제외
        - **구체적이고 좁은 키워드**만 추출 (예: "중국인 범죄", "중국인 무비자", "중국인 사기")

        **검색 키워드 규칙**:
        1. 최대 3개까지만 (너무 많으면 "기타"가 늘어남)
        2. 각 키워드는 2-4단어로 제한
        3. "~에 대해", "~관련" 같은 불필요한 말 제거

        **예시**:
        - 질문: "최근 중국인 관련 사건" → 키워드: ["중국인 범죄", "중국인 사기"]
        - 질문: "부동산 PF 문제" → 키워드: ["부동산 PF"]

        **날짜 관련 힌트를 반드시 감지하세요**:
        - "최근", "요즘" → 최근 1개월
        - "어제", "오늘" → 오늘
        - "이번 주" → 최근 7일
        - "한 달", "1개월" → 최근 30일
        - "작년" → 1년 전

        다음 3가지 중 하나로 분류:

        1. **구체적 단일 주제** (예: "이재명 1심 선고")
        2. **광범위한 주제** (예: "최근 중국인 관련 사건")
        3. **너무 모호함** (예: "요즘 이슈가 뭐야?")

        JSON 형식으로만 답변:
        {{
            "category": "1" 또는 "2" 또는 "3",
            "reason": "판단 이유",
            "search_keywords": ["단순키워드1", "단순키워드2"],  // ⭐ 실제 검색 가능한 단어만
            "date_range": {{"days": 30}}  // 날짜 힌트 감지 시 일수 지정
        }}"""

        try:
            response = self.gemini_model.generate_content(intent_check_prompt)
            response_text = response.text.strip()
            
            if '```json' in response_text:
                response_text = response_text.split('```json')[1].split('```')[0].strip()
            
            import json
            intent_result = json.loads(response_text)
            
            category = intent_result.get('category', '1')
            keywords = intent_result.get('search_keywords', [user_query])
            

            # ⭐ 이 부분을 추가하세요:
            date_range = intent_result.get('date_range', {})
            days_ago = date_range.get('days', 30)  # 기본값 30일

            logger.info(f"날짜 범위: 최근 {days_ago}일")

            # ⭐ 카테고리 1: 구체적 단일 주제 → 바로 검색
            if category == '1':
                logger.info(f"구체적 질문으로 판단: {keywords}")
                return (keywords, False, False, days_ago)
            
            # ⭐ 카테고리 2: 광범위한 주제 → 검색 후 그룹핑
            elif category == '2':
                logger.info(f"광범위한 질문으로 판단: {keywords}")
                return (keywords, True, False)  # needs_grouping=True
            
            # ⭐ 카테고리 3: 너무 모호함 → 추천 키워드 제공
            else:
                logger.info("너무 모호한 질문 - 추천 키워드 생성")
                
            suggestion_prompt = f"""사용자가 "{user_query}"라고 물었습니다.
            이 질문은 너무 모호합니다. 다음 3가지 카테고리로 구체적인 검색 키워드를 제안하세요:

            1. **정치/사회**: 정치, 법률, 사회 이슈 관련
            2. **경제/산업**: 경제, 기업, 부동산, 주식 관련
            3. **국제/안보**: 외교, 국제 분쟁, 안보 관련

            각 카테고리당 2-3개씩 총 6-9개 제안.

            JSON 형식으로만 답변:
            {{
                "categories": {{
                    "정치·사회": ["추천1", "추천2", "추천3"],
                    "경제·산업": ["추천1", "추천2"],
                    "국제·안보": ["추천1", "추천2"]
                }},
                "popular_now": ["현재 가장 많이 검색되는 주제 1개"]
            }}"""
                            
            sugg_response = self.gemini_model.generate_content(suggestion_prompt)
            sugg_text = sugg_response.text.strip()
                
            if '```json' in sugg_text:
                sugg_text = sugg_text.split('```json')[1].split('```')[0].strip()
                
            suggestion_data = json.loads(sugg_text)
            suggestions = suggestion_data.get('suggestions', [])
                
            return ([], False, True, suggestions)  # is_too_vague=True
        
        except Exception as e:
            logger.error(f"의도 파악 실패: {e}")
            return ([user_query.strip()], False, False)
   


    def calculate_topic_importance(self, topic: str, articles: List[Dict], 
                                user_query: str, all_articles_count: int) -> float:
        """
        객관적 데이터 + 사용자 의도를 결합한 중요도 계산
        
        Args:
            topic: 주제명 (예: "캄보디아 사기단")
            articles: 해당 주제의 기사 리스트
            user_query: 사용자 원래 질문 (예: "최근 중국인 관련 사건")
            all_articles_count: 전체 기사 수
        
        Returns:
            0~100 사이의 중요도 점수
        """
        try:
            # ========================================
            # 1️⃣ 객관적 점수 (60%) - 주관 없음
            # ========================================
            
            # 1-1. 기사 수 비율 (전체의 몇 %인가?)
            article_ratio = len(articles) / max(all_articles_count, 1)
            article_score = min(article_ratio * 100, 25)  # 최대 25점
            
            # 1-2. 언론사 다양성 (여러 언론사가 다루는가?)
            outlets = set(art.get('outlet', 'unknown') for art in articles)
            outlet_diversity_score = len(outlets) * 10  # KBS+SBS=20점, 한쪽만=10점
            
            # 1-3. 최신성 (최근 24시간 내 기사가 많은가?)
            from datetime import datetime, timedelta
            recent_count = 0
            now = datetime.now()
            
            for article in articles:
                date_str = article.get('date', '')
                if date_str:
                    try:
                        # "2025.10.15" 형식 파싱
                        article_date = datetime.strptime(date_str, "%Y.%m.%d")
                        if (now - article_date).days <= 1:  # 최근 24시간
                            recent_count += 1
                    except:
                        pass
            
            recency_score = (recent_count / len(articles)) * 15 if articles else 0
            
            objective_score = article_score + outlet_diversity_score + recency_score
            
            # ========================================
            # 2️⃣ 사용자 의도 점수 (40%)
            # ========================================
            
            # 2-1. 검색 키워드 추출 (사용자 질문에서)
            import re
            # 한글 2-4글자 명사 추출 (간단한 방법)
            query_keywords = re.findall(r'[가-힣]{2,4}', user_query)
            # 불용어 제거
            stopwords = {'최근', '관련', '사건', '이슈', '뉴스', '있는', '대해', '알려', '찾아'}
            query_keywords = [kw for kw in query_keywords if kw not in stopwords]
            
            # 2-2. 주제명에 키워드 포함 여부
            topic_match_score = 0
            for keyword in query_keywords[:3]:  # 최대 3개 키워드만
                if keyword in topic:
                    topic_match_score += 10  # 키워드 1개당 10점
            
            # 2-3. 기사 제목에 키워드 평균 등장 횟수
            keyword_freq = 0
            for article in articles:
                title = article.get('title', '')
                for keyword in query_keywords[:3]:
                    keyword_freq += title.count(keyword)
            
            avg_keyword_freq = keyword_freq / len(articles) if articles else 0
            keyword_freq_score = min(avg_keyword_freq * 5, 20)  # 최대 20점
            
            intent_score = topic_match_score + keyword_freq_score
            
            # ========================================
            # 3️⃣ 최종 점수 계산 (가중 평균)
            # ========================================
            final_score = (objective_score * 0.6) + (intent_score * 0.4)
            
            # ========================================
            # 4️⃣ 특수 규칙 (선택적)
            # ========================================
            # "기타" 주제는 자동으로 패널티
            if topic == "기타":
                final_score *= 0.5  # 50% 감점
            
            # 점수 범위 제한
            final_score = max(0, min(final_score, 100))
            
            logger.info(f"""
    ┌─ 주제 중요도 계산: '{topic}' 
    ├─ 📊 객관 점수: {objective_score:.1f}/60
    │  ├─ 기사 비율: {article_score:.1f}/25 ({len(articles)}/{all_articles_count})
    │  ├─ 언론사: {outlet_diversity_score:.1f}/20 ({len(outlets)}개사)
    │  └─ 최신성: {recency_score:.1f}/15 (최근 {recent_count}개)
    ├─ 🎯 의도 점수: {intent_score:.1f}/40
    │  ├─ 주제 매칭: {topic_match_score:.1f}/30
    │  └─ 제목 빈도: {keyword_freq_score:.1f}/20
    └─ ✅ 최종 점수: {final_score:.1f}/100
            """)
            
            return final_score
            
        except Exception as e:
            logger.error(f"중요도 계산 실패: {e}")
            import traceback
            traceback.print_exc()
            return 50.0  # 에러 시 중간값


    def search_multi_outlet(self, query: str, outlets: List[str] = None, 
                        max_per_outlet: int = 10,
                        start_date: str = None,  # ⭐ 추가
                        end_date: str = None) -> Dict[str, List[Dict]]:  # ⭐ 추가
        """여러 언론사에서 동시 검색"""
        if outlets is None:
            outlets = ['kbs', 'sbs', 'ytn', 'yonhap']
        
        logger.info(f"다중 검색: {outlets}, 키워드: '{query}', 기간: {start_date}~{end_date}")
        
        all_results = {}
        
        for outlet in outlets:
            scraper = SCRAPER_MAP.get(outlet.lower())
            if not scraper:
                continue
            
            try:
                articles = scraper.search_articles(
                    query=query,
                    max_articles=max_per_outlet,
                    start_date=start_date,  # ⭐ 전달
                    end_date=end_date        # ⭐ 전달
                )
                all_results[outlet] = articles
                logger.info(f"{outlet.upper()}: {len(articles)}개")
                
            except Exception as e:
                logger.error(f"{outlet} 검색 실패: {e}")
                all_results[outlet] = []
        
        return all_results


       
    def analyze_multiple_articles(self, articles_by_outlet: Dict[str, List[Dict]], 
                                original_query: str,
                                full_articles: List[Dict] = None,
                                enable_ocr: bool = False,
                                enable_whisper: bool = False) -> Dict[str, Any]:
        """여러 기사를 종합 분석하고, 통계 및 차트까지 생성합니다."""
        
        logger.info("=== 종합 분석 시작 (통계/차트 포함) ===")
        
        all_articles_content = []
        article_metadata = []
        processed_articles_by_outlet = {}

        # ⭐⭐⭐ 이 부분을 추가하세요 (함수 맨 앞에) ⭐⭐⭐
        seen_titles = set()  # 중복 체크용
        
        # ⭐ 1단계: 모든 기사 본문 수집
        if full_articles:
            logger.info(f"제공된 {len(full_articles)}개의 기사 원문을 재사용합니다.")
            
            # ⭐⭐⭐ 여기서 중복 제거 ⭐⭐⭐
            for article in full_articles:
                title = article.get('title', '')
                
                # 제목 정규화 (공백/특수문자 제거)
                normalized_title = re.sub(r'[\s\[\]【】\(\)]+', '', title)
                
                # 중복 체크
                if normalized_title in seen_titles:
                    logger.info(f"중복 기사 건너뛰기: {title[:40]}...")
                    continue
                
                seen_titles.add(normalized_title)
                all_articles_content.append(article)
                
                outlet = article.get('outlet', 'unknown')
                if outlet not in processed_articles_by_outlet:
                    processed_articles_by_outlet[outlet] = []
                
                processed_articles_by_outlet[outlet].append({'title': article['title']})
                article_metadata.append({
                    'outlet': outlet,
                    'title': article['title'],
                    'url': article['url'],
                    'date': article.get('date', '날짜 정보 없음')
                })
        else:
            # 기존 스크래핑 로직 (여기도 중복 체크 추가)
            logger.info("기사 원문이 제공되지 않아 새로 스크래핑을 시작합니다.")
            for outlet, articles in articles_by_outlet.items():
                processed_articles_by_outlet[outlet] = []
                for article in articles[:20]:
                    try:
                        title = article.get('title', '')
                        normalized_title = re.sub(r'[\s\[\]【】\(\)]+', '', title)
                        
                        # ⭐ 중복 체크
                        if normalized_title in seen_titles:
                            logger.info(f"중복 기사 건너뛰기: {title[:40]}...")
                            continue
                        
                        seen_titles.add(normalized_title)
                        
                        logger.info(f"[{outlet}] {article['title'][:50]}... 수집 중")
                        
                        scraper = SCRAPER_MAP.get(outlet.lower())
                        article_data = scraper.scrape_article_content(
                            article['url'],
                            thumbnail_url=article.get('thumbnail_url'),
                            enable_whisper=enable_whisper
                        )

                        # ⭐ 제목이 실패한 경우 원래 검색 결과의 제목 사용
                        if article_data.title in ["제목 없음", "오류", ""] or len(article_data.title) < 5:
                            article_data.title = article.get('title', '제목 정보 없음')
                            logger.info(f"제목을 검색 결과에서 복원: {article_data.title[:40]}...")
                        
                        # OCR, Whisper는 새로 스크래핑할 때만 수행
                        if enable_ocr and article_data.image_paths: self._process_images_ocr(article_data)
                        if enable_whisper and article_data.video_paths: self._process_videos_whisper(article_data)
                        
                        content_data = {
                            'outlet': outlet, 
                            'title': article_data.title, 
                            'content': article_data.main_text,
                            'url': article_data.url, # full_articles 형식 통일
                            'date': article.get('date', '날짜 정보 없음') # full_articles 형식 통일
                        }
                        all_articles_content.append(content_data)

                        processed_articles_by_outlet[outlet].append({'title': article_data.title})
                        article_metadata.append({
                            'outlet': outlet, 
                            'title': article_data.title, 
                            'url': article_data.url,
                            'date': article.get('date', '날짜 정보 없음')
                        })
                        
                    except Exception as e:
                        logger.error(f"기사 수집 실패: {article['url']}, {e}")
                        continue
        
        if not all_articles_content:
            return {'error': '분석할 기사를 수집하지 못했습니다.', 'articles': []}
        
        logger.info(f"총 {len(all_articles_content)}개 기사 수집 완료")
        
        # 2단계: Gemini로 종합 분석
        analysis_result = self._generate_comprehensive_analysis(all_articles_content, original_query)
        
        # 3단계: 꼬리 질문 생성
        follow_up_questions = self._generate_follow_up_questions(analysis_result, original_query)
        
        # 4단계: 워드 클라우드 생성
        wordcloud_image = self.generate_wordcloud(all_articles_content)

        # 5단계: 통계 계산 및 차트 생성
        logger.info("통계 계산 및 차트 생성 시작...")
        outlet_stats = self.statistics_analyzer.calculate_outlet_stats(processed_articles_by_outlet)
        outlet_keywords = self.statistics_analyzer.calculate_outlet_keywords(all_articles_content)
        keyword_freq = self.statistics_analyzer.calculate_keyword_frequency(all_articles_content)
        # ⭐⭐⭐ 새로운 통계 추가 ⭐⭐⭐
        timeline_data = self.statistics_analyzer.calculate_timeline_distribution(article_metadata)
        people_data = self.statistics_analyzer.extract_key_people(all_articles_content)

        outlet_chart_b64 = self.chart_generator.generate_outlet_comparison_chart(outlet_stats)
        keyword_chart_b64 = self.chart_generator.generate_keyword_chart(keyword_freq)
        # ⭐ 새로운 차트
        timeline_chart_b64 = self.chart_generator.generate_timeline_chart(timeline_data)
        people_chart_b64 = self.chart_generator.generate_people_chart(people_data)
        logger.info("통계 계산 및 차트 생성 완료")

        # 6단계: 모든 결과를 하나로 합쳐서 반환
        return {
            'summary': analysis_result.get('summary', ''),
            'key_points': analysis_result.get('key_points', []),
            'controversies': analysis_result.get('controversies', []),
            'outlet_comparison': analysis_result.get('outlet_comparison', {}),
            'keywords': analysis_result.get('keywords', []),
            'timeline': timeline_data,           # ⭐ 추가
            'key_people': people_data,           # ⭐ 추가
            'follow_up_questions': follow_up_questions,
            'source_articles': article_metadata,
            'total_articles': len(all_articles_content),
            'wordcloud_image': wordcloud_image,
            'statistics': {
                'outlet_stats': outlet_stats,
                'outlet_keywords': outlet_keywords,  # ⭐ 추가
                'keyword_frequency': keyword_freq,
                'total_articles_processed': sum(stats['total_count'] for stats in outlet_stats.values())
            },
            'charts': {
                'outlet_comparison': outlet_chart_b64,
                'keyword_frequency': keyword_chart_b64,
                'timeline': timeline_chart_b64,      # ⭐ 추가  
                'people': people_chart_b64          # ⭐ 추가
            }
        }

    def group_articles_by_topic(self, articles_by_outlet: Dict[str, List[Dict]], 
                            original_query: str) -> Dict[str, List[Dict]]:
        """제목 + 본문 첫 200자 기반 그룹핑 (속도와 정확도 균형)"""
        
        if not self.gemini_model:
            # 폴백 로직
            all_articles = []
            for outlet, articles in articles_by_outlet.items():
                for article in articles:
                    article['outlet'] = outlet
                    all_articles.append(article)
            return {"전체": {"articles": all_articles, "summary": "전체 기사"}}
        
        logger.info("제목+본문 샘플 기반 그룹핑 시작...")
        
        # ⭐ 각 기사의 제목 + 본문 첫 200자 수집
        enriched_articles = []
        MAX_ARTICLES = 100
        
        all_articles_list = []
        for outlet, articles in articles_by_outlet.items():
            for article in articles:
                article['outlet'] = outlet
                all_articles_list.append(article)
        
        all_articles_list.sort(key=lambda x: x.get('date', ''), reverse=True)
        articles_to_process = all_articles_list[:MAX_ARTICLES]
        
        for i, article in enumerate(articles_to_process):
            try:
                scraper = SCRAPER_MAP.get(article['outlet'].lower())
                
                # ⭐ 본문 전체가 아닌 첫 500자만 가져오기 (빠름)
                article_data = scraper.scrape_article_content(
                    article['url'], 
                    thumbnail_url=article.get('thumbnail_url'), # 썸네일 정보 전달
                    enable_whisper=False
                )

                # ⭐ 제목이 실패한 경우 원래 검색 결과의 제목 사용
                if article_data.title in ["제목 없음", "오류", ""] or len(article_data.title) < 5:
                    article_data.title = article.get('title', '제목 정보 없음')
                    logger.info(f"제목을 검색 결과에서 복원: {article_data.title[:40]}...")
                
                # 제목 + 본문 샘플 조합
                preview = f"[{article['outlet'].upper()}] {article_data.title}\n"
                preview += article_data.main_text[:200]  # ⭐ 첫 200자만
                
                enriched_articles.append({
                    "original_info": article,
                    "preview": preview
                })
                
                logger.info(f"샘플 수집 ({i+1}/{len(articles_to_process)}): {article['title'][:30]}...")
                
            except Exception as e:
                logger.warning(f"샘플 수집 실패: {e}")
                # 실패해도 제목만이라도 사용
                enriched_articles.append({
                    "original_info": article,
                    "preview": f"[{article['outlet']}] {article['title']}"
                })
        
        if len(enriched_articles) < 3:
            return {
                "전체": {
                    "articles": [a['original_info'] for a in enriched_articles],
                    "summary": "전체 기사"
                }
            }
        
        # ⭐ AI에게 제목+본문샘플 전달하여 그룹핑
        previews_text = "\n\n".join([
            f"{i+1}. {a['preview']}" 
            for i, a in enumerate(enriched_articles)
        ])
        
        grouping_prompt = f"""You are analyzing Korean news articles. The user asked: "{original_query}"

        Below are article previews (title + first 200 chars):

        {previews_text}

        **Task**: Group these articles into 3-5 topics based on CONTENT (not just titles).

        **Rules**:
        1. Every article MUST be assigned to exactly ONE group
        2. Use neutral Korean topic names (2-6 words, e.g., "해외 범죄 단속", "피해자 지원")
        3. If unsure, use "기타" group

        **Output ONLY valid JSON** (no markdown, no extra text):

        {{
        "groups": [
            {{
            "topic": "Korean topic name here",
            "article_numbers": [1, 3, 5],
            "summary": "Brief Korean summary"
            }}
        ]
        }}

        Respond with JSON only.
        """
        
        try:
            response = self.gemini_model.generate_content(grouping_prompt)
            response_text = response.text.strip()
            
            # ⭐⭐⭐ JSON 코드 블록 추출 ⭐⭐⭐
            if '```json' in response_text:
                response_text = response_text.split('```json')[1].split('```')[0].strip()
            
            # ⭐⭐⭐ JSON 정제: 불완전한 문자열 처리 ⭐⭐⭐
            import re
            
            # 1. 줄바꿈/탭 제거 (JSON 파싱 방해 요소)
            response_text = re.sub(r'[\r\n\t]+', ' ', response_text)
            
            # 2. 연속된 공백을 하나로 압축
            response_text = re.sub(r'\s+', ' ', response_text)
            
            # 3. 마지막 중괄호 뒤의 쓰레기 제거
            last_brace = response_text.rfind('}')
            if last_brace != -1:
                response_text = response_text[:last_brace + 1]
            
            # 4. JSON 파싱 시도
            import json
            grouping_result = json.loads(response_text)
            
            # 그룹 구성
            grouped = {}
            assigned_indices = set()
            
            for group in grouping_result.get('groups', []):
                topic = group['topic']
                summary = group.get('summary', '')
                grouped[topic] = {'articles': [], 'summary': summary}
                
                for num in group['article_numbers']:
                    if 0 <= num - 1 < len(enriched_articles):
                        article_info = enriched_articles[num - 1]['original_info']
                        grouped[topic]['articles'].append(article_info)
                        assigned_indices.add(num - 1)
            
            # 누락된 기사 처리
            unassigned = [
                enriched_articles[i]['original_info'] 
                for i in range(len(enriched_articles)) 
                if i not in assigned_indices
            ]
            
            if unassigned:
                if "기타" not in grouped:
                    grouped["기타"] = {'articles': [], 'summary': "기타 기사"}
                grouped["기타"]['articles'].extend(unassigned)
            
            logger.info(f"✅ 그룹핑 완료: {list(grouped.keys())}")
            return grouped
            
        except Exception as e:
            logger.error(f"그룹핑 실패: {e}")
            # 폴백
            all_articles = [a['original_info'] for a in enriched_articles]
            return {"전체": {"articles": all_articles, "summary": "전체 기사"}}



    def _generate_comprehensive_analysis(self, articles: List[Dict], query: str) -> Dict[str, Any]:
        """Gemini로 종합 분석 생성 - 동적 프롬프트 버전"""
        
        if not self.gemini_model:
            return { 'summary': 'Gemini API가 초기화되지 않았습니다.' } # 간단하게 반환
        
        # --- 1. 프롬프트 생성을 위한 준비 ---
        
        # 기사 내용 정리
        articles_text = ""
        # 분석 대상 언론사 목록 추출 (중복 제거)
        present_outlets = sorted(list(set(article['outlet'] for article in articles)))
        
        for i, article in enumerate(articles, 1):
            articles_text += f"\n\n--- 기사 {i} [{article['outlet'].upper()}] ---\n"
            articles_text += f"제목: {article['title']}\n"
            articles_text += f"내용: {article['content'][:1500]}...\n"

        # --- 2. 'outlet_comparison' 부분을 동적으로 생성 ---
        # 예: "kbs": "KBS 보도의 고유한 관점...", "sbs": "SBS 보도의 고유한 관점..."
        outlet_comparison_prompt_part = ",\n".join([
            f'            "{outlet}": "{outlet.upper()} 보도의 고유한 관점이나 강조점 요약"'
            for outlet in present_outlets
        ])

        # --- 3. 동적으로 생성된 부분을 포함하여 최종 프롬프트 조립 ---
        prompt = f"""당신은 대한민국 최고의 뉴스 분석가입니다. 수집된 여러 기사를 종합하여 사용자가 사건의 핵심을 '단 5초' 만에 파악할 수 있도록 보고서를 작성해주세요.

        **사용자 질문**: "{query}"

        **분석 대상 언론사**: {', '.join(o.upper() for o in present_outlets)}

        **수집된 기사들**:
        {articles_text}

        ---

        **요구사항**:
        반드시 다음 JSON 형식에 맞춰 답변해주세요. JSON 외의 다른 텍스트는 절대 포함하지 마세요.

        {{
            "summary": [
                "📌 [헤드라인] 사건의 **핵심**을 한 문장으로 요약",
                "→ [원인/배경] 왜 이런 일이 발생했는지에 대한 설명",
                "→ [피해 실태] 구체적으로 어떤 피해가 발생했는지 설명",
                "→ [정부 대응] 현재 정부나 관련 기관이 어떻게 대응하고 있는지 설명",
                "→ [전망/우려] 앞으로 예상되는 문제나 우려 사항"
            ],
            "key_points": [
                "첫 번째 핵심 사실",
                "두 번째 핵심 사실",
                "세 번째 핵심 사실"
            ],
            "controversies": [
                "첫 번째 주요 쟁점 제목|해당 쟁점에 대한 상세 설명입니다.",
                "두 번째 주요 쟁점 제목|두 번째 쟁점에 대한 상세 설명입니다."
            ],
            "outlet_comparison": {{
        {outlet_comparison_prompt_part}
            }},
            "keywords": ["핵심키워드1", "핵심키워드2", "핵심키워드3", "핵심키워드4", "핵심키워드5"]
        }}

        **작성 규칙 (매우 중요!)**:
        1. `summary`: 반드시 5개 항목의 리스트(배열)여야 합니다. 각 항목에서 가장 중요한 단어는 마크다운(**단어**)으로 감싸 강조해주세요.
        2. `controversies`: 반드시 **문자열 리스트(배열)**여야 합니다. 각 문자열은 '제목'과 '설명'을 **파이프(|) 문자 하나로만 구분**해야 합니다.
        - ⭐ 쟁점이 없으면 빈 배열 []을 반환하세요. "해당 없음" 같은 텍스트는 절대 사용하지 마세요.
        3. `outlet_comparison`: 제시된 **모든** 언론사에 대한 분석을 각각 제공해야 합니다.
        """
        
        try:
            response = self.gemini_model.generate_content(prompt)
            response_text = response.text.strip()
            
            # JSON 추출 (```json ... ``` 제거)
            match = re.search(r'```json\s*(\{.*?\})\s*```', response_text, re.DOTALL)
            if match:
                json_text = match.group(1)
            else:
                start = response_text.find('{')
                end = response_text.rfind('}')
                if start != -1 and end != -1:
                    json_text = response_text[start:end+1]
                else:
                    raise json.JSONDecodeError("JSON 객체를 찾을 수 없습니다.", response_text, 0)

            result = json.loads(json_text)
            
            # ⭐⭐⭐ 이 부분을 통째로 교체하세요 ⭐⭐⭐
            # 쟁점 데이터 검증 및 변환
            controversies_raw = result.get('controversies', [])
            valid_controversies = []
            
            if isinstance(controversies_raw, list):
                for item in controversies_raw:
                    # 이미 파이프(|)로 구분된 문자열인 경우
                    if isinstance(item, str) and '|' in item:
                        parts = item.split('|', 1)  # 첫 번째 | 기준으로만 분리
                        if len(parts) == 2 and len(parts[0].strip()) > 2 and len(parts[1].strip()) > 5:
                            valid_controversies.append({
                                'title': parts[0].strip(),
                                'description': parts[1].strip()
                            })
                    
                    # 딕셔너리 형태인 경우 (Gemini가 다른 형식으로 반환했을 때)
                    elif isinstance(item, dict):
                        title = item.get('title', '') or item.get('topic', '') or item.get('name', '')
                        desc = item.get('description', '') or item.get('content', '') or item.get('detail', '')
                        
                        if title and desc and len(title.strip()) > 2 and len(desc.strip()) > 5:
                            valid_controversies.append({
                                'title': title.strip(),
                                'description': desc.strip()
                            })
            
            # 최소 1개는 있어야 함 (기사가 많은데 쟁점이 없을 리 없음)
            if not valid_controversies and len(articles) > 5:
                logger.warning("쟁점이 파싱되지 않음 - 재시도 필요")
                # 폴백: 간단한 쟁점 생성
                valid_controversies.append({
                    'title': '주요 논란점',
                    'description': '기사 분석 결과, 여러 의견이 엇갈리고 있으나 구체적인 쟁점 추출에 실패했습니다.'
                })
            
            result['controversies'] = valid_controversies
            
            logger.info(f"✅ 종합 분석 완료 - 쟁점 {len(valid_controversies)}개 파싱")
            return result
            
        except (json.JSONDecodeError, ValueError) as e:
            logger.error(f"JSON 파싱 실패: {e}")
            logger.debug(f"AI 원본 응답: {response_text[:500]}")
            return {
                'summary': ["AI 응답 파싱에 실패했습니다."],
                'key_points': [], 
                'controversies': [],
                'outlet_comparison': {}, 
                'keywords': []
            }
        except Exception as e:
            logger.error(f"종합 분석 실패: {e}")
            return { 'summary': [f'분석 중 오류 발생: {str(e)}'] }

    def _generate_follow_up_questions(self, analysis: Dict, original_query: str) -> List[str]:
        """꼬리 질문 3개 생성"""
        
        if not self.gemini_model:
            return [
                "이 사건의 배경은 무엇인가요?",
                "앞으로 어떻게 될까요?",
                "다른 나라는 어떤가요?"
            ]
        
        prompt = f"""다음 뉴스 분석 결과를 본 사용자가 추가로 궁금해할 만한 질문 3개를 생성하세요.

    **원래 질문**: "{original_query}"

    **분석 요약**: 
    {analysis.get('summary', '')}

    **요구사항**:
    1. 자연스러운 구어체 질문으로 작성
    2. 분석 결과에서 자연스럽게 이어지는 질문
    3. 각 질문은 한 줄로 끝내기
    4. 번호나 특수문자 없이 질문만 출력
    5. 각 질문은 줄바꿈으로 구분

    예시:
    이 정책이 일반 국민에게는 어떤 영향을 줄까요?
    다른 나라는 이 문제를 어떻게 해결했나요?
    전문가들은 이 상황을 어떻게 평가하나요?"""

        try:
            response = self.gemini_model.generate_content(prompt)
            questions_text = response.text.strip()
            
            # 줄바꿈으로 분리
            questions = [q.strip() for q in questions_text.split('\n') if q.strip()]
            
            # 정확히 3개만 반환
            return questions[:3] if len(questions) >= 3 else questions + [
                "이 사건의 역사적 배경은 무엇인가요?",
                "앞으로 어떻게 전개될까요?",
                "관련된 다른 이슈는 무엇이 있나요?"
            ][:3 - len(questions)]
            
        except Exception as e:
            logger.error(f"꼬리 질문 생성 실패: {e}")
            return [
                "이 사건의 배경은 무엇인가요?",
                "앞으로 어떻게 될까요?",
                "전문가들의 의견은 어떤가요?"
            ]

# ==================== ⭐ 여기까지 추가 ⭐ ====================

    def generate_wordcloud(self, articles_content: List[Dict]) -> str:
        """
        기사들의 내용을 분석하여 워드 클라우드 이미지를 생성하고 Base64로 반환
        (Java 불필요 - 간단한 한국어 처리 사용)
        """
        try:
            logger.info("워드 클라우드 생성 시작...")
            
            # 1. 모든 기사 본문 합치기
            all_text = " ".join([article['content'] for article in articles_content])
            
            if not all_text or len(all_text) < 50:
                logger.warning("텍스트가 너무 짧아 워드 클라우드를 생성할 수 없습니다")
                return ""
            
            # 2. 간단한 한국어 명사 추출 (정규식 기반 - Java 불필요)
            import re
            
            # 한글 2-6글자 단어 추출
            korean_words = re.findall(r'[가-힣]{2,6}', all_text)
            
            # ⭐⭐⭐ 이 부분을 완전히 교체하세요 ⭐⭐⭐
            stopwords = {
                # === 기본 불용어 ===
                '이', '가', '을', '를', '은', '는', '에', '에서', '에게', '으로', '로', '의', '도', '만', 
                '까지', '부터', '와', '과', '하고', '이나', '나', '든지', '던지', '라도', '마저', '조차',
                
                # === 지시어/대명사 ===
                '그', '저', '이', '그것', '저것', '이것', '그곳', '저곳', '여기', '거기', '저기',
                '그는', '그녀', '그들', '우리', '나', '너', '자신', '당신', '누구', '무엇', '어디',
                
                # === 동사/형용사 어간 ===
                '하다', '되다', '있다', '없다', '이다', '아니다', '같다', '많다', '크다', '작다',
                '않다', '못하다', '좋다', '나쁘다', '싶다', '보다', '주다', '받다', '가다', '오다',
                '하는', '되는', '있는', '없는', '이는', '같은', '많은', '한다', '된다', '했다', '됐다',
                
                # === 뉴스 상투어 (대폭 확장) ===
                '기자', '뉴스', '것', '등', '및', '수', '년', '월', '일', '시', '분', '초',
                '대', '위', '씨', '명', '개', '번', '곳', '때', '중', '더', '또', '매우', '너무',
                '통해', '따라', '대한', '위한', '관련', '지난', '최근', '다음', '이번', '오늘', '어제',
                '기사', '보도', '취재', '인터뷰', '발표', '밝혔다', '전했다', '말했다', '했다', '있다',
                '있고', '하고', '되고', '이고', '라고', '고', '면서', '면', '지만', '지', '니다',
                
                # === YTN 특유 표현 제거 ===
                '앵커', '에어', '김우성', '설명', '겁니다', '니다', '습니다', '있습니다', '없습니다',
                '합니다', '됩니다', '입니다', '겠습니다', '거든요', '잖아요', '잖습니까', '까요',
                '데이터', '자료', '경우', '문제', '상황', '시간', '방법', '내용', '이유', '결과',
                '과정', '부분', '대상', '이후', '현재', '당시', '사실', '정도', '전체', '일부',
                
                # === 접속사/부사 ===
                '그러나', '하지만', '그래서', '따라서', '그리고', '또한', '또는', '즉', '만약', '만일',
                '매우', '참', '과연', '아마', '혹시', '결국', '다시', '다만', '특히', '주로',
                
                # === 단위/숫자 관련 ===
                '천', '만', '억', '조', '개', '명', '건', '회', '번', '차', '권', '장', '곳', '명',
                '달러', '원', '엔', '위안', '유로', '파운드',
                
                # === 시간/날짜 표현 ===
                '오전', '오후', '새벽', '아침', '점심', '저녁', '밤', '낮', '주말', '평일',
                '올해', '작년', '내년', '지난해', '금년', '내달', '지난달', '이달',
                
                # === 기타 불필요 표현 ===
                '때문', '만큼', '인해', '의해', '위해', '통해', '대해', '거나', '보니까',
                '해서', '되어', '있어', '없어', '하면', '되면', '있으면', '없으면',
                '이런', '저런', '그런', '어떤', '어느', '무슨', '아무', '모든', '여러',
                '각', '각각', '서로', '함께', '같이', '혼자', '단독', '공동', '전',
                
                # === 조사 완전 제거 ===
                '에게서', '에게로', '한테', '한테서', '께서', '에다가', '부터', '까지만',
            }
            
            filtered_words = [word for word in korean_words 
                            if word not in stopwords and len(word) >= 2]
            
            # 4. 단어 빈도 계산
            from collections import Counter
            word_counts = Counter(filtered_words)
            
            # ⭐ 상위 100개 단어만 사용 (50 → 100으로 증가)
            top_words = dict(word_counts.most_common(100))
            
            if not top_words:
                logger.warning("추출된 단어가 없습니다")
                return ""
            
            logger.info(f"추출된 주요 단어 수: {len(top_words)}")
            logger.info(f"상위 10개 단어: {list(top_words.keys())[:10]}")  # ⭐ 디버깅용
            
            # 5. 워드 클라우드 생성
            import platform
            
            if platform.system() == 'Windows':
                font_path = 'C:/Windows/Fonts/malgun.ttf'
            elif platform.system() == 'Darwin':
                font_path = '/System/Library/Fonts/AppleSDGothicNeo.ttc'
            else:
                font_path = '/usr/share/fonts/truetype/nanum/NanumGothic.ttf'
            
            wordcloud = WordCloud(
                font_path=font_path,
                width=800,
                height=400,
                background_color='white',
                colormap='viridis',
                relative_scaling=0.5,
                min_font_size=10,
                max_words=100  # ⭐ 80 → 100으로 증가
            ).generate_from_frequencies(top_words)
            
            
            # 6. 이미지를 메모리에 저장
            import matplotlib
            matplotlib.use('Agg')  # GUI 없이 실행
            import matplotlib.pyplot as plt
            
            plt.figure(figsize=(10, 5))
            plt.imshow(wordcloud, interpolation='bilinear')
            plt.axis('off')
            plt.tight_layout(pad=0)
            
            from io import BytesIO
            buffer = BytesIO()
            plt.savefig(buffer, format='png', dpi=100, bbox_inches='tight')
            buffer.seek(0)
            plt.close()
            
            # 7. Base64로 인코딩
            import base64
            image_base64 = base64.b64encode(buffer.read()).decode('utf-8')
            
            logger.info("워드 클라우드 생성 완료")
            return image_base64
            
        except Exception as e:
            logger.error(f"워드 클라우드 생성 실패: {e}")
            import traceback
            traceback.print_exc()
            return ""




    def run_single_article_analysis(self, url: str, media_outlet: str, update_callback=None, thumbnail_url: str = None, enable_ocr: bool = True, enable_whisper: bool = True) -> ArticleData:
        """단일 기사 분석 실행 - 개선된 버전"""
        if update_callback is None:
            update_callback = lambda x: logger.info(x)
            
        scraper = SCRAPER_MAP.get(media_outlet.lower())
        if not scraper:
            raise ValueError(f"지원하지 않는 언론사: {media_outlet}. 지원 언론사: {self.get_supported_outlets()}")

        try:
            # 1단계: 뉴스 콘텐츠 수집
            update_callback("1/4: 뉴스 콘텐츠 수집 중...")
            article_data = scraper.scrape_article_content(url, thumbnail_url=thumbnail_url)
            
            if not article_data.main_text or "찾을 수 없습니다" in article_data.main_text:
                logger.warning("본문 내용이 부족합니다")
            
            # 2단계: 미디어 분석 (OCR) - ⭐ 조건부 실행
            if enable_ocr:
                update_callback("2/4: 이미지 OCR 분석 중...")
                self._process_images_ocr(article_data)
            else:
                update_callback("2/4: 이미지 OCR 건너뜀 (비활성화)")
            
            # 3단계: 미디어 분석 (음성인식) - ⭐ 조건부 실행
            if enable_whisper:
                update_callback("3/4: 동영상 음성인식 중...")
                self._process_videos_whisper(article_data)
            else:
                update_callback("3/4: 동영상 음성인식 건너뜀 (비활성화)")
            
            # 4단계: AI 종합 분석
            update_callback("4/4: AI 종합 분석 중...")
            self._generate_ai_analysis(article_data)
            
            update_callback("분석 완료!")
            return article_data
            
        except Exception as e:
            logger.error(f"기사 분석 중 오류 발생: {e}")
            update_callback(f"분석 실패: {str(e)}")
            raise
    
    def _process_images_ocr(self, article_data: ArticleData):
        """이미지 OCR 처리"""
        if not self.media_processor:
            return
            
        for img_path in article_data.image_paths:
            try:
                if os.path.exists(img_path):
                    ocr_result = self.media_processor.ocr_image(img_path)
                    if ocr_result and ocr_result.strip():
                        article_data.ocr_texts[os.path.basename(img_path)] = ocr_result
                else:
                    logger.warning(f"이미지 파일을 찾을 수 없음: {img_path}")
            except Exception as e:
                logger.error(f"OCR 처리 실패 {img_path}: {e}")
    
    def _process_videos_whisper(self, article_data: ArticleData):
        """동영상 음성인식 처리"""
        if not self.media_processor:
            return
            
        for video_path in article_data.video_paths:
            try:
                if os.path.exists(video_path):
                    whisper_result = self.media_processor.transcribe_video(video_path)
                    if whisper_result and whisper_result.strip():
                        article_data.whisper_texts[os.path.basename(video_path)] = whisper_result
                else:
                    logger.warning(f"동영상 파일을 찾을 수 없음: {video_path}")
            except Exception as e:
                logger.error(f"음성인식 처리 실패 {video_path}: {e}")
    
    def _generate_ai_analysis(self, article_data: ArticleData):
        """AI 분석 생성 - 안전 필터링 대응 (수정됨)"""
        if not self.gemini_model:
            article_data.gemini_summary = "Gemini API가 초기화되지 않아 AI 분석을 수행할 수 없습니다."
            return
        
        try:
            prompt = self._create_analysis_prompt(article_data)
            response = self.gemini_model.generate_content(prompt)
            
            # ✅ 1단계: 먼저 response.text로 직접 접근 시도 (가장 간단한 방법)
            try:
                article_data.gemini_summary = response.text
                logger.info("AI 분석 정상 완료")
                return
            except ValueError as e:
                # response.text 접근 실패 시 (안전 필터링 등) 아래 로직 진행
                logger.warning(f"response.text 접근 실패: {e}")
            
            # ✅ 2단계: candidates 체크
            if not response.candidates:
                article_data.gemini_summary = "응답 후보가 생성되지 않았습니다.\n\n"
                article_data.gemini_summary += self._create_simple_summary(article_data)
                return
            
            candidate = response.candidates[0]
            
            # ✅ 3단계: finish_reason을 문자열로 변환하여 체크
            finish_reason_str = str(candidate.finish_reason) if hasattr(candidate, 'finish_reason') else 'UNKNOWN'
            logger.info(f"Finish reason: {finish_reason_str}")
            
            # ✅ 4단계: finish_reason 패턴 매칭 (정수/문자열/enum 모두 대응)
            if 'STOP' in finish_reason_str or finish_reason_str == '1':
                # 정상 완료
                try:
                    if hasattr(candidate.content, 'parts') and candidate.content.parts:
                        article_data.gemini_summary = candidate.content.parts[0].text
                        logger.info("정상 분석 완료 (STOP)")
                    else:
                        article_data.gemini_summary = "응답이 생성되었지만 내용을 가져올 수 없습니다."
                except Exception as e:
                    logger.error(f"텍스트 추출 실패: {e}")
                    article_data.gemini_summary = "응답 처리 중 오류 발생"
            
            elif 'SAFETY' in finish_reason_str or finish_reason_str == '2':
                # 안전 필터링
                logger.warning("안전 필터링 발동")
                article_data.gemini_summary = self._handle_safety_filter(article_data)
            
            elif 'RECITATION' in finish_reason_str or finish_reason_str == '3':
                # 저작권 문제
                logger.warning("저작권 문제 감지")
                article_data.gemini_summary = "저작권 문제로 인해 분석을 완료할 수 없습니다.\n\n"
                article_data.gemini_summary += self._create_simple_summary(article_data)
            
            elif 'MAX_TOKENS' in finish_reason_str or 'LENGTH' in finish_reason_str:
                # 토큰 제한
                logger.warning("토큰 제한 도달")
                try:
                    # 불완전하더라도 생성된 내용 사용
                    if hasattr(candidate.content, 'parts') and candidate.content.parts:
                        article_data.gemini_summary = candidate.content.parts[0].text
                        article_data.gemini_summary += "\n\n[참고: 응답이 길이 제한으로 잘렸을 수 있습니다]"
                    else:
                        article_data.gemini_summary = self._create_simple_summary(article_data)
                except:
                    article_data.gemini_summary = self._create_simple_summary(article_data)
            
            else:
                # 기타 알 수 없는 이유
                logger.warning(f"알 수 없는 완료 상태: {finish_reason_str}")
                article_data.gemini_summary = f"알 수 없는 완료 상태 ({finish_reason_str})\n\n"
                article_data.gemini_summary += self._create_simple_summary(article_data)
                
        except Exception as e:
            logger.error(f"Gemini 분석 중 예외 발생: {e}")
            import traceback
            traceback.print_exc()
            article_data.gemini_summary = f"AI 분석 중 오류 발생: {str(e)}\n\n"
            article_data.gemini_summary += self._create_simple_summary(article_data)

    def _handle_safety_filter(self, article_data: ArticleData) -> str:
        """안전 필터링 발생시 대체 분석"""
        return f"""📋 기본 분석 보고서 (AI 안전 필터링으로 인한 대체 분석)

    🎯 기사 개요
    • 제목: {article_data.title}
    • 본문 길이: {len(article_data.main_text)}자
    • 이미지: {len(article_data.image_paths)}개
    • 동영상: {len(article_data.video_paths)}개

    📝 내용 요약
    {self._create_simple_summary(article_data)}

    💡 참고사항
    AI 안전 필터링으로 인해 상세 분석을 제공할 수 없습니다. 
    기사 내용에 민감한 주제가 포함되어 있을 수 있습니다."""

    def _create_simple_summary(self, article_data: ArticleData) -> str:
        """간단한 요약 생성 (AI 없이)"""
        text = article_data.main_text
        if not text or len(text) < 50:
            return "본문 내용이 충분하지 않아 요약을 생성할 수 없습니다."
        
        # 간단한 키워드 기반 요약
        sentences = [s.strip() for s in text.split('.') if len(s.strip()) > 20]
        
        # 처음 3문장 또는 200자까지만 요약으로 사용
        summary_sentences = sentences[:3]
        summary = '. '.join(summary_sentences)
        
        if len(summary) > 200:
            summary = summary[:200] + "..."
        
        return summary

    def _create_analysis_prompt(self, data: ArticleData) -> str:
        """Gemini용 분석 프롬프트 - 단순화 버전"""
        
        # OCR, Whisper 텍스트 정리 (기존 로직 유지)
        ocr_content = ""
        if data.ocr_texts:
            ocr_items = [f"- {fn}: {txt.strip()}" for fn, txt in data.ocr_texts.items() if txt.strip()]
            ocr_content = "\n".join(ocr_items) if ocr_items else "No image text extracted"
        else:
            ocr_content = "No image text extracted"
        
        whisper_content = ""
        if data.whisper_texts:
            whisper_items = [f"- {fn}: {txt.strip()}" for fn, txt in data.whisper_texts.items() if txt.strip()]
            whisper_content = "\n".join(whisper_items) if whisper_items else "No video transcript available"
        else:
            whisper_content = "No video transcript available"
        
        # ✅ 테스트 코드와 동일한 단순한 구조
        prompt = f"""[OBJECTIVE]
    Analyze the following Korean news article. Extract factual information and provide structured analysis.

    [INPUT DATA]
    - Article Title: {data.title}
    - URL: {data.url}
    - Collection Time: {data.scraped_at}

    - Main Body Text:
    ---
    {data.main_text}
    ---

    - Image OCR Results:
    {ocr_content}

    - Video Transcript:
    {whisper_content}

    [REQUESTED OUTPUT FORMAT]
    Provide analysis in the following structure (in Korean):

    ## 핵심 내용 요약
    [2-3 sentences summarizing the main topic]

    ## 주요 사실
    - [Key fact 1]
    - [Key fact 2]
    - [Key fact 3]

    ## 배경 및 맥락
    [Brief background context]

    ## 예상 영향
    - 단기: [Short-term implications]
    - 장기: [Long-term implications]

    ## 멀티미디어 분석
    [If OCR or transcript data exists, explain how they relate to the main text]

    Keep the analysis between 800-1200 characters."""
        
        return prompt

    def run_batch_analysis(self, media_outlet: str, max_articles: int = 5, update_callback=None) -> List[ArticleData]:
        """배치 분석 실행"""
        if update_callback is None:
            update_callback = lambda x: logger.info(x)
        
        results = []
        
        try:
            # 뉴스 목록 가져오기
            update_callback(f"{media_outlet}에서 뉴스 목록 가져오는 중...")
            articles = self.get_latest_news_list(media_outlet, max_articles)
            
            if not articles:
                update_callback("분석할 뉴스가 없습니다.")
                return results
            
            update_callback(f"{len(articles)}개 기사 분석 시작...")
            
            for i, article in enumerate(articles, 1):
                try:
                    update_callback(f"[{i}/{len(articles)}] {article['title'][:50]}... 분석 중")
                    result = self.run_single_article_analysis(
                        article['url'], 
                        media_outlet, 
                        lambda msg: update_callback(f"  └ {msg}")
                    )
                    results.append(result)
                    time.sleep(2)  # 서버 부하 방지
                except Exception as e:
                    logger.error(f"기사 분석 실패: {article['url']}, {e}")
                    update_callback(f"  └ 실패: {str(e)}")
                    continue
            
            update_callback(f"배치 분석 완료: {len(results)}/{len(articles)}개 성공")
            return results
            
        except Exception as e:
            logger.error(f"배치 분석 실패: {e}")
            update_callback(f"배치 분석 실패: {str(e)}")
            return results
    
    def save_analysis_results(self, results: List[ArticleData], filename: str = None) -> str:
        """분석 결과 저장"""
        if not filename:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"news_analysis_{timestamp}.json"
        
        try:
            # JSON 직렬화 가능한 형태로 변환
            serializable_results = []
            for result in results:
                result_dict = {
                    'url': result.url,
                    'title': result.title,
                    'main_text': result.main_text,
                    'image_paths': result.image_paths,
                    'video_paths': result.video_paths,
                    'ocr_texts': result.ocr_texts,
                    'whisper_texts': result.whisper_texts,
                    'gemini_summary': result.gemini_summary,
                    'source_url': result.source_url,
                    'scraped_at': result.scraped_at
                }
                serializable_results.append(result_dict)
            
            with open(filename, 'w', encoding='utf-8') as f:
                json.dump(serializable_results, f, ensure_ascii=False, indent=2)
            
            logger.info(f"분석 결과 저장 완료: {filename}")
            return filename
            
        except Exception as e:
            logger.error(f"결과 저장 실패: {e}")
            raise

    def load_analysis_results(self, filename: str) -> List[ArticleData]:
        """저장된 분석 결과 불러오기"""
        try:
            with open(filename, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            results = []
            for item in data:
                article_data = ArticleData(
                    url=item['url'],
                    title=item['title'],
                    main_text=item['main_text'],
                    image_paths=item.get('image_paths', []),
                    video_paths=item.get('video_paths', []),
                    ocr_texts=item.get('ocr_texts', {}),
                    whisper_texts=item.get('whisper_texts', {}),
                    gemini_summary=item.get('gemini_summary', ''),
                    source_url=item.get('source_url', ''),
                    scraped_at=item.get('scraped_at', '')
                )
                results.append(article_data)
            
            logger.info(f"분석 결과 불러오기 완료: {filename}, {len(results)}개 기사")
            return results
            
        except Exception as e:
            logger.error(f"결과 불러오기 실패: {e}")
            raise

    def generate_summary_report(self, results: List[ArticleData]) -> str:
        """종합 보고서 생성"""
        if not results:
            return "분석된 기사가 없습니다."
        
        if not self.gemini_model:
            return "Gemini API가 초기화되지 않아 종합 보고서를 생성할 수 없습니다."
        
        try:
            # 기사들의 핵심 정보 추출
            articles_summary = []
            for i, result in enumerate(results, 1):
                summary = f"{i}. {result.title}\n"
                summary += f"   - URL: {result.url}\n"
                summary += f"   - 분석: {result.gemini_summary[:200]}...\n"
                articles_summary.append(summary)
            
            prompt = f"""다음은 {len(results)}개의 뉴스 기사에 대한 개별 분석 결과입니다.
이를 바탕으로 전체적인 뉴스 트렌드와 패턴을 분석한 종합 보고서를 작성해주세요.

**개별 기사 분석 결과:**
{chr(10).join(articles_summary)}

**종합 보고서 작성 요구사항:**
1. 주요 뉴스 트렌드 식별
2. 공통 주제나 연관성 분석  
3. 사회적 이슈의 우선순위
4. 향후 전망 및 예측
5. 시사점 및 제언

800-1000자 분량으로 작성해주세요."""

            response = self.gemini_model.generate_content(prompt)
            return response.text
            
        except Exception as e:
            logger.error(f"종합 보고서 생성 실패: {e}")
            return f"종합 보고서 생성 실패: {str(e)}"


class MediaProcessor:
    """미디어 처리 클래스 (OCR, 음성인식 등)"""
    
    def __init__(self):
        self.setup_done = False
        self._setup_processors()
    
    def _setup_processors(self):
        """프로세서 설정"""
        try:
            # OCR 설정 (예: easyocr, tesseract 등)
            # 실제 구현시 필요한 라이브러리 임포트
            self.setup_done = True
            logger.info("MediaProcessor 초기화 완료")
        except Exception as e:
            logger.warning(f"MediaProcessor 초기화 실패: {e}")
    
    def ocr_image(self, image_path: str) -> str:
        """이미지 OCR 처리"""
        if not self.setup_done:
            return ""
        
        try:
            # 실제 OCR 구현
            # 예: easyocr, tesseract 등 사용
            logger.info(f"OCR 처리: {image_path}")
            return "OCR 결과 예시 텍스트"
        except Exception as e:
            logger.error(f"OCR 처리 실패: {e}")
            return ""
    
    def transcribe_video(self, video_path: str) -> str:
        """동영상 음성인식 처리"""
        if not self.setup_done:
            return ""
        
        try:
            # 실제 음성인식 구현
            # 예: whisper, speech_recognition 등 사용
            logger.info(f"음성인식 처리: {video_path}")
            return "음성인식 결과 예시 텍스트"
        except Exception as e:
            logger.error(f"음성인식 처리 실패: {e}")
            return ""


def main():
    """메인 실행 함수"""
    print("=== 뉴스 분석 엔진 ===")
    
    # 미디어 프로세서 초기화
    media_processor = MediaProcessor()
    
    # 분석 엔진 초기화
    analyzer = AnalysisEngine(media_processor)
    
    print(f"지원 언론사: {', '.join(analyzer.get_supported_outlets())}")
    
    while True:
        print("\n=== 메뉴 ===")
        print("1. 단일 기사 분석")
        print("2. 배치 분석 (여러 기사)")
        print("3. 저장된 결과 불러오기")
        print("4. 종합 보고서 생성")
        print("5. 종료")
        
        choice = input("\n선택하세요 (1-5): ").strip()
        
        try:
            if choice == '1':
                # 단일 기사 분석
                url = input("분석할 기사 URL을 입력하세요: ").strip()
                outlet = input("언론사를 입력하세요 (kbs/naver/yonhap): ").strip().lower()
                
                if outlet not in analyzer.get_supported_outlets():
                    print(f"지원하지 않는 언론사입니다. 지원: {analyzer.get_supported_outlets()}")
                    continue
                
                def progress_callback(msg):
                    print(f"  진행상황: {msg}")
                
                result = analyzer.run_single_article_analysis(url, outlet, progress_callback)
                
                print(f"\n=== 분석 결과 ===")
                print(f"제목: {result.title}")
                print(f"본문 길이: {len(result.main_text)}자")
                print(f"이미지: {len(result.image_paths)}개")
                print(f"동영상: {len(result.video_paths)}개")
                print(f"\nAI 분석 결과:\n{result.gemini_summary}")
                
                # 결과 저장 옵션
                save_choice = input("\n결과를 저장하시겠습니까? (y/n): ").strip().lower()
                if save_choice == 'y':
                    filename = analyzer.save_analysis_results([result])
                    print(f"저장 완료: {filename}")
            
            elif choice == '2':
                # 배치 분석
                outlet = input("언론사를 입력하세요 (kbs/naver/yonhap): ").strip().lower()
                max_count = int(input("분석할 기사 수를 입력하세요 (기본값: 5): ").strip() or "5")
                
                if outlet not in analyzer.get_supported_outlets():
                    print(f"지원하지 않는 언론사입니다. 지원: {analyzer.get_supported_outlets()}")
                    continue
                
                def batch_callback(msg):
                    print(f"배치 진행: {msg}")
                
                results = analyzer.run_batch_analysis(outlet, max_count, batch_callback)
                
                print(f"\n=== 배치 분석 완료 ===")
                print(f"성공적으로 분석된 기사: {len(results)}개")
                
                for i, result in enumerate(results, 1):
                    print(f"{i}. {result.title[:50]}...")
                
                # 결과 저장
                if results:
                    filename = analyzer.save_analysis_results(results)
                    print(f"결과 저장 완료: {filename}")
            
            elif choice == '3':
                # 저장된 결과 불러오기
                filename = input("불러올 파일명을 입력하세요: ").strip()
                
                try:
                    results = analyzer.load_analysis_results(filename)
                    print(f"\n=== 불러온 결과 ===")
                    print(f"기사 수: {len(results)}개")
                    
                    for i, result in enumerate(results, 1):
                        print(f"{i}. {result.title}")
                        print(f"   분석 시간: {result.scraped_at}")
                        print(f"   AI 분석: {result.gemini_summary[:100]}...")
                        print()
                        
                except Exception as e:
                    print(f"파일 불러오기 실패: {e}")
            
            elif choice == '4':
                # 종합 보고서 생성
                filename = input("분석 결과 파일명을 입력하세요: ").strip()
                
                try:
                    results = analyzer.load_analysis_results(filename)
                    
                    print("종합 보고서 생성 중...")
                    summary_report = analyzer.generate_summary_report(results)
                    
                    print(f"\n=== 종합 보고서 ===")
                    print(summary_report)
                    
                    # 보고서 저장
                    report_filename = f"summary_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
                    with open(report_filename, 'w', encoding='utf-8') as f:
                        f.write(f"뉴스 분석 종합 보고서\n")
                        f.write(f"생성 시간: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                        f.write(f"분석 대상: {len(results)}개 기사\n")
                        f.write("="*50 + "\n\n")
                        f.write(summary_report)
                    
                    print(f"\n종합 보고서 저장: {report_filename}")
                    
                except Exception as e:
                    print(f"종합 보고서 생성 실패: {e}")
            
            elif choice == '5':
                print("프로그램을 종료합니다.")
                break
            
            else:
                print("잘못된 선택입니다. 1-5 사이의 숫자를 입력하세요.")
                
        except KeyboardInterrupt:
            print("\n\n사용자에 의해 중단되었습니다.")
            break
        except Exception as e:
            print(f"오류 발생: {e}")
            continue


if __name__ == "__main__":
    main()