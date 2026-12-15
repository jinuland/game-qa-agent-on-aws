#!/usr/bin/env python3
"""시연용 PDF 기획서를 만든다 (2쪽, 글과 표). 내용은 시연을 위해 지은 예시이고 SuperTuxKart의 공식 기획서가 아니다.

    python3 demo/make_demo_pdf.py demo/inputs/03_STK_경주_결과와_그랑프리_기획서_데모.pdf
"""
import sys

import matplotlib
matplotlib.use("pdf")
matplotlib.rcParams["pdf.fonttype"] = 42          # 글자를 그림이 아니라 글로 넣는다 (복사와 검색이 되게)
from matplotlib import font_manager
from matplotlib.backends.backend_pdf import PdfPages
import matplotlib.pyplot as plt

FONT = "/System/Library/Fonts/Supplemental/AppleGothic.ttf"
font_manager.fontManager.addfont(FONT)
matplotlib.rcParams["font.family"] = font_manager.FontProperties(fname=FONT).get_name()

PAGES = [
    [("h1", "SuperTuxKart 경주 결과와 그랑프리 기획서 (데모용)"),
     ("note", "이 문서는 QA 대화 콘솔 시연을 위해 만든 예시입니다. 공식 기획서가 아니며 게임에서 확인하지 않은 내용이 있습니다."),
     ("p", "문서 버전 0.2, 대상 빌드 SuperTuxKart 1.4 (Windows)"),
     ("h2", "1. 경주 결과 화면"),
     ("li", "경주를 끝까지 마치면 경주 결과 화면이 표시된다."),
     ("li", "경주 결과 화면에는 순위표가 보이고, 카트마다 순위와 완주 시간이 표시된다."),
     ("li", "내 카트의 줄은 다른 줄과 구분되는 색으로 강조된다."),
     ("li", "경주 결과 화면에서 Restart를 누르면 같은 트랙과 같은 카트로 경주가 다시 시작된다."),
     ("li", "경주 결과 화면에서 Back to the menu를 누르면 메인 메뉴로 돌아간다."),
     ("h2", "2. 난이도별 상대 카트 수"),
     ("p", "경기 설정 화면에서 고른 난이도에 따라 상대 카트의 기본 수가 정해진다."),
     ("table", [["난이도", "상대 카트 기본 수", "잠김 여부"],
                ["Novice", "3", "처음부터 열려 있음"],
                ["Intermediate", "5", "처음부터 열려 있음"],
                ["Expert", "7", "처음부터 열려 있음"],
                ["SuperTux", "9", "스토리 모드를 진행해야 열림"]]),
     ("li", "상대 카트 수는 경기 설정 화면에서 0에서 19 사이로 바꿀 수 있다.")],
    [("h2", "3. 그랑프리"),
     ("li", "경기 설정 화면의 게임 모드에서 Grand Prix를 고르면 그랑프리 선택 화면이 표시된다."),
     ("li", "그랑프리는 트랙 여러 개를 정해진 순서로 이어서 달린다."),
     ("li", "트랙 하나가 끝날 때마다 경주 결과 화면에 이번 경주의 점수와 누적 점수가 함께 표시된다."),
     ("li", "마지막 트랙이 끝나면 그랑프리 최종 순위 화면이 표시된다."),
     ("li", "그랑프리 도중에 일시 정지 메뉴에서 Exit race를 누르면 그랑프리 전체가 끝나고 메뉴로 돌아간다."),
     ("h2", "4. 경주 중 화면 표시"),
     ("li", "경주 화면 왼쪽 위에 현재 순위가, 오른쪽 아래에 속도계가 표시된다."),
     ("li", "니트로를 모으면 속도계 옆의 니트로 게이지가 올라간다."),
     ("li", "마지막 바퀴에 들어가면 화면에 Final lap 문구가 잠깐 표시된다."),
     ("h2", "5. 용어"),
     ("table", [["용어", "뜻", "다른 이름"],
                ["그랑프리", "트랙 여러 개를 이어 달려 점수를 겨루는 경기", "Grand Prix, GP"],
                ["누적 점수", "그랑프리에서 지금까지 얻은 점수의 합", "Total points"],
                ["니트로 게이지", "모은 니트로의 양을 보여 주는 막대", "Nitro bar"]])],
]


def draw(pdf, blocks, page_no):
    fig = plt.figure(figsize=(8.27, 11.69))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.axis("off")
    y = 0.93
    for kind, body in blocks:
        if kind == "h1":
            ax.text(0.08, y, body, fontsize=16, weight="bold"); y -= 0.035
        elif kind == "h2":
            y -= 0.012
            ax.text(0.08, y, body, fontsize=13, weight="bold"); y -= 0.032
        elif kind == "note":
            ax.text(0.08, y, body, fontsize=8.5, color="#555555"); y -= 0.028
        elif kind == "p":
            ax.text(0.08, y, body, fontsize=10); y -= 0.028
        elif kind == "li":
            ax.text(0.09, y, "•  " + body, fontsize=10); y -= 0.026
        elif kind == "table":
            widths = [0.2, 0.36, 0.28] if len(body[0]) == 3 else None
            h = 0.026 * len(body)
            t = ax.table(cellText=body[1:], colLabels=body[0], colWidths=widths, cellLoc="left",
                         bbox=[0.08, y - h + 0.012, 0.84, h])
            t.auto_set_font_size(False); t.set_fontsize(9.5)
            for (r, _c), cell in t.get_celld().items():
                cell.set_edgecolor("#999999")
                if r == 0:
                    cell.set_facecolor("#eeeeee")
            y -= h + 0.016
    ax.text(0.5, 0.04, f"{page_no} / {len(PAGES)}", fontsize=9, ha="center", color="#555555")
    pdf.savefig(fig)
    plt.close(fig)


if __name__ == "__main__":
    with PdfPages(sys.argv[1]) as pdf:
        for n, blocks in enumerate(PAGES, 1):
            draw(pdf, blocks, n)
    print("written", sys.argv[1])
