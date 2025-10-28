# 📁 analytics/chart_generator.py

import matplotlib
matplotlib.use('Agg')  # GUI 백엔드 없이 실행하기 위한 설정
import matplotlib.pyplot as plt
import base64
from io import BytesIO
import logging
import platform

logger = logging.getLogger(__name__)

class ChartGenerator:
    """차트 생성을 담당하는 클래스"""

    def __init__(self):
        self._setup_fonts()

    def _setup_fonts(self):
        """운영체제에 맞는 한글 폰트를 설정합니다."""
        try:
            system_name = platform.system()
            if system_name == 'Windows':
                font_family = 'Malgun Gothic'
            elif system_name == 'Darwin': # macOS
                font_family = 'AppleGothic'
            else: # Linux
                # Nanum 폰트가 설치되어 있어야 합니다.
                # sudo apt-get install fonts-nanum*
                font_family = 'NanumGothic'
            
            plt.rcParams['font.family'] = font_family
            plt.rcParams['axes.unicode_minus'] = False # 마이너스 부호 깨짐 방지
            logger.info(f"'{font_family}' 폰트가 설정되었습니다.")
        except Exception as e:
            logger.error(f"폰트 설정 실패: {e}. 차트의 한글이 깨질 수 있습니다.")

    def _fig_to_base64(self, fig) -> str:
        """Matplotlib Figure 객체를 Base64 문자열로 변환합니다."""
        buffer = BytesIO()
        fig.savefig(buffer, format='png', dpi=100, bbox_inches='tight')
        buffer.seek(0)
        image_base64 = base64.b64encode(buffer.read()).decode('utf-8')
        plt.close(fig) # 메모리 누수 방지를 위해 Figure 객체를 닫습니다.
        return image_base64

    def generate_outlet_comparison_chart(self, stats: dict) -> str:
        """언론사별 기사 수 비교 막대 차트를 생성합니다."""
        if not stats:
            return ""
            
        fig, ax = plt.subplots(figsize=(10, 6))
        
        outlets = list(stats.keys())
        counts = [stats[o]['total_count'] for o in outlets]
        
        colors = ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728'][:len(outlets)]
        bars = ax.bar(outlets, counts, color=colors)
        
        ax.set_title('언론사별 기사 수 비교', fontsize=16, fontweight='bold')
        ax.set_ylabel('기사 수', fontsize=12)
        ax.tick_params(axis='x', labelsize=12)
        
        # 막대 위에 숫자 표시
        for bar in bars:
            yval = bar.get_height()
            ax.text(bar.get_x() + bar.get_width()/2.0, yval, int(yval), va='bottom', ha='center')

        plt.tight_layout()
        return self._fig_to_base64(fig)

    def generate_keyword_chart(self, keyword_freq: dict) -> str:
        """키워드 빈도 수평 막대 차트를 생성합니다."""
        if not keyword_freq:
            logger.warning("키워드 빈도 데이터가 비어있습니다")
            return ""

        fig, ax = plt.subplots(figsize=(12, 8))
        
        # ⭐ dict → list of tuples 변환
        keyword_items = list(keyword_freq.items())[:15]  # 상위 15개
        keywords = [item[0] for item in keyword_items]
        freqs = [item[1] for item in keyword_items]
        
        if not keywords:
            logger.warning("추출된 키워드가 없습니다")
            plt.close(fig)
            return ""
        
        ax.barh(keywords, freqs, color='#4e79a7')
        ax.set_title('주요 키워드 Top 15', fontsize=16, fontweight='bold')
        ax.set_xlabel('빈도 수', fontsize=12)
        ax.invert_yaxis() # 빈도가 높은 것이 위로 오도록
        
        # 막대 옆에 숫자 표시
        for i, v in enumerate(freqs):
            ax.text(v + 0.5, i, str(v), color='blue', va='center', fontweight='bold')

        plt.tight_layout()
        return self._fig_to_base64(fig)
    
    def generate_timeline_chart(self, timeline_data: dict) -> str:
        """날짜별 기사 발행 추이 선 그래프"""
        if not timeline_data:
            return ""
        
        fig, ax = plt.subplots(figsize=(12, 6))
        
        dates = list(timeline_data.keys())
        counts = list(timeline_data.values())
        
        ax.plot(dates, counts, marker='o', linewidth=2, markersize=8, color='#2ca02c')
        ax.fill_between(range(len(dates)), counts, alpha=0.3, color='#2ca02c')
        
        ax.set_title('날짜별 기사 발행 추이', fontsize=16, fontweight='bold')
        ax.set_xlabel('날짜', fontsize=12)
        ax.set_ylabel('기사 수', fontsize=12)
        ax.grid(True, alpha=0.3)
        
        # x축 레이블 회전
        plt.xticks(rotation=45, ha='right')
        
        plt.tight_layout()
        return self._fig_to_base64(fig)
    
    def generate_people_chart(self, people_data: list) -> str:
        """핵심 인물 등장 빈도 막대 차트"""
        if not people_data:
            return ""
        
        fig, ax = plt.subplots(figsize=(10, 7))
        
        people = [p[0] for p in people_data[:10]]
        counts = [p[1] for p in people_data[:10]]
        
        ax.barh(people, counts, color='#e377c2')
        ax.set_title('핵심 인물 등장 빈도 Top 10', fontsize=16, fontweight='bold')
        ax.set_xlabel('등장 횟수', fontsize=12)
        ax.invert_yaxis()
        
        for i, v in enumerate(counts):
            ax.text(v + 0.5, i, str(v), va='center', fontweight='bold')
        
        plt.tight_layout()
        return self._fig_to_base64(fig)