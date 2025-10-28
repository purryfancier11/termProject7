import requests
import json
from datetime import datetime, timedelta

# --- 테스트 설정 ---
QUERY = "외국인 건강보험"
API_URL = "https://reco.kbs.co.kr/v2/search"

# 테스트할 날짜 (최근 1년으로 넓게 설정)
END_DATE = datetime.now()
START_DATE = END_DATE - timedelta(days=365)

# 브라우저 흉내용 헤더
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Referer': 'https://news.kbs.co.kr/'
}

# --- 테스트 함수 ---
def test_kbs_search(params_override, description):
    # 기본 파라미터
    base_params = {
        'target': 'newstotal',
        'keyword': QUERY,
        'page': 1,
        'page_size': 10,
        'sort_option': 'date'
    }
    
    # 테스트할 파라미터로 기본값 덮어쓰기
    params = {**base_params, **params_override}

    print(f"\n===== {description} =====")
    print(f"요청 파라미터: {json.dumps(params, ensure_ascii=False)}")

    try:
        response = requests.get(API_URL, params=params, headers=HEADERS, timeout=10)
        response.raise_for_status()
        
        data = response.json()
        
        if data.get('status') == 200 and 'data' in data:
            search_results = data['data']
            result_count = len(search_results)
            
            # ⭐️⭐️⭐️ 성공/실패를 명확하게 표시 ⭐️⭐️⭐️
            if result_count > 0:
                print(f"✅✅✅ [성공] 검색된 기사 수: {result_count}개")
                for i, item in enumerate(search_results[:3]):
                    print(f"  {i+1}. {item.get('title')}")
            else:
                print(f"❌ [실패] 검색된 기사 수: 0개")
        else:
            print(f"❌ API 오류: {data.get('reason', '알 수 없는 오류')}")

    except requests.RequestException as e:
        print(f"❌ 네트워크 오류: {e}")
    except json.JSONDecodeError:
        print(f"❌ JSON 파싱 오류. 응답 내용: {response.text[:200]}")

# --- 실험 시작 ---
if __name__ == '__main__':
    print(f"'{QUERY}' 키워드로 최근 1년간의 뉴스를 검색합니다...")

    # 실험 1: 이전 코드 방식 (YYYY.MM.DD) + searchfield='all'
    test_kbs_search({
        'sdate': START_DATE.strftime('%Y.%m.%d'),
        'edate': END_DATE.strftime('%Y.%m.%d'),
        'searchfield': 'all'
    }, "실험 1: YYYY.MM.DD 형식")

    # 실험 2: YYYYMMDD 형식 + searchfield='all'
    test_kbs_search({
        'sdate': START_DATE.strftime('%Y%m%d'),
        'edate': END_DATE.strftime('%Y%m%d'),
        'searchfield': 'all'
    }, "실험 2: YYYYMMDD 형식")
    
    # 실험 3: YYYY-MM-DD 형식 + searchfield='all'
    test_kbs_search({
        'sdate': START_DATE.strftime('%Y-%m-%d'),
        'edate': END_DATE.strftime('%Y-%m-%d'),
        'searchfield': 'all'
    }, "실험 3: YYYY-MM-DD 형식")

    # 실험 4: YYYY.MM.DD 형식, 하지만 searchfield 파라미터 제거
    test_kbs_search({
        'sdate': START_DATE.strftime('%Y.%m.%d'),
        'edate': END_DATE.strftime('%Y.%m.%d')
    }, "실험 4: YYYY.MM.DD 형식, 'searchfield' 없음")

    # 실험 5: 아예 날짜 파라미터 없이 요청 (전체 기간 검색)
    test_kbs_search({
        'searchfield': 'all'
    }, "실험 5: 날짜 없이 검색")
    
    # 실험 6: 아예 날짜와 searchfield 모두 없이 최소한의 파라미터로 요청
    test_kbs_search({}, "실험 6: 날짜와 'searchfield' 모두 없이 검색")