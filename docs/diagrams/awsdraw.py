"""AWS 방식 아키텍처 그림을 SVG로 그리는 작은 도우미.

AWS Architecture Icons 패키지(Asset-Package_07312025)를 푼 폴더에서 아이콘 SVG를 읽어 그림 안에 넣는다.
이 패키지에는 AgentCore 아이콘이 없어서 AgentCore는 Amazon Bedrock 아이콘("bedrock")으로 그린다.
"""
import re
from pathlib import Path

V = "07312025"
INK, SUB = "#232F3E", "#414D5C"
GREY, TEAL, PURPLE, ORANGE, AI = "#7D8998", "#00A4A6", "#8C4FFF", "#ED7100", "#01A88D"


def _icon_paths(pkg: Path) -> dict:
    svc = pkg / f"Architecture-Service-Icons_{V}"
    res = pkg / f"Resource-Icons_{V}"
    grp = pkg / f"Architecture-Group-Icons_{V}"
    gen = res / "Res_General-Icons" / "Res_48_Light"
    return {
        "alb": svc / "Arch_Networking-Content-Delivery/48/Arch_Elastic-Load-Balancing_48.svg",
        "eks": svc / "Arch_Containers/48/Arch_Amazon-Elastic-Kubernetes-Service_48.svg",
        "bedrock": svc / "Arch_Artificial-Intelligence/48/Arch_Amazon-Bedrock_48.svg",
        "lambda": svc / "Arch_Compute/48/Arch_AWS-Lambda_48.svg",
        "dcv": svc / "Arch_Compute/48/Arch_Amazon-DCV_48.svg",
        "dynamodb": svc / "Arch_Database/48/Arch_Amazon-DynamoDB_48.svg",
        "neptune": svc / "Arch_Database/48/Arch_Amazon-Neptune_48.svg",
        "aurora": svc / "Arch_Database/48/Arch_Amazon-Aurora_48.svg",
        "elasticache": svc / "Arch_Database/48/Arch_Amazon-ElastiCache_48.svg",
        "opensearch": svc / "Arch_Analytics/48/Arch_Amazon-OpenSearch-Service_48.svg",
        "s3": svc / "Arch_Storage/48/Arch_Amazon-Simple-Storage-Service_48.svg",
        "sqs": svc / "Arch_App-Integration/48/Arch_Amazon-Simple-Queue-Service_48.svg",
        "sns": svc / "Arch_App-Integration/48/Arch_Amazon-Simple-Notification-Service_48.svg",
        "sfn": svc / "Arch_App-Integration/48/Arch_AWS-Step-Functions_48.svg",
        "ssm": svc / "Arch_Management-Governance/48/Arch_AWS-Systems-Manager_48.svg",
        "cloudwatch": svc / "Arch_Management-Governance/48/Arch_Amazon-CloudWatch_48.svg",
        "cloudtrail": svc / "Arch_Management-Governance/48/Arch_AWS-CloudTrail_48.svg",
        "iam": svc / "Arch_Security-Identity-Compliance/48/Arch_AWS-Identity-and-Access-Management_48.svg",
        "secrets": svc / "Arch_Security-Identity-Compliance/48/Arch_AWS-Secrets-Manager_48.svg",
        "rolesanywhere": res / "Res_Security-Identity-Compliance/Res_AWS-Identity-Access-Management_IAM-Roles-Anywhere_48.svg",
        "container": res / "Res_Containers/Res_Amazon-Elastic-Container-Service_Container-1_48.svg",
        "users": gen / "Res_Users_48_Light.svg",
        "client": gen / "Res_Client_48_Light.svg",
        "mobile": gen / "Res_Mobile-client_48_Light.svg",
        "chat": gen / "Res_Chat_48_Light.svg",
        "gear": gen / "Res_Gear_48_Light.svg",
        "app": gen / "Res_Generic-Application_48_Light.svg",
        "camera": gen / "Res_Camera_48_Light.svg",
        "internet": gen / "Res_Internet_48_Light.svg",
        "metrics": gen / "Res_Metrics_48_Light.svg",
        "g_cloud": grp / "AWS-Cloud-logo_32.svg",
        "g_region": grp / "Region_32.svg",
        "g_vpc": grp / "Virtual-private-cloud-VPC_32.svg",
        "g_subnet": grp / "Private-subnet_32.svg",
        "g_corp": grp / "Corporate-data-center_32.svg",
        "g_ec2": grp / "EC2-instance-contents_32.svg",
    }


class Canvas:
    def __init__(self, pkg, w, h):
        self.icons = _icon_paths(Path(pkg))
        self.w, self.h = w, h
        self.o = []
        self._uid = 0
        self.o.append(f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{w}" height="{h}" '
                      f'viewBox="0 0 {w} {h}" font-family="Amazon Ember, Apple SD Gothic Neo, AppleGothic, Noto Sans KR, sans-serif">')
        self.o.append('<defs>'
                      '<marker id="ae" markerUnits="userSpaceOnUse" markerWidth="10" markerHeight="10" refX="9" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#232F3E"/></marker>'
                      '<marker id="as" markerUnits="userSpaceOnUse" markerWidth="10" markerHeight="10" refX="1" refY="5" orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="#232F3E"/></marker>'
                      '</defs>')
        self.o.append(f'<rect width="{w}" height="{h}" fill="#ffffff"/>')

    def icon(self, name, cx, cy, size=64):
        """아이콘 SVG의 내용을 중첩 svg로 넣는다. id가 겹치지 않게 접두어를 붙인다."""
        self._uid += 1
        raw = self.icons[name].read_text(encoding="utf-8")
        m = re.search(r"<svg\b([^>]*)>(.*)</svg>", raw, re.S)
        attrs, inner = m.group(1), m.group(2)
        vb = re.search(r'viewBox="([^"]+)"', attrs)
        vb = vb.group(1) if vb else "0 0 48 48"
        inner = re.sub(r"<title>.*?</title>", "", inner, flags=re.S)
        p = f"i{self._uid}_"
        inner = re.sub(r'\bid="([^"]+)"', lambda g: f'id="{p}{g.group(1)}"', inner)
        inner = re.sub(r"url\(#([^)]+)\)", lambda g: f"url(#{p}{g.group(1)})", inner)
        inner = re.sub(r'href="#([^"]+)"', lambda g: f'href="#{p}{g.group(1)}"', inner)
        self.o.append(f'<svg x="{cx - size / 2:.1f}" y="{cy - size / 2:.1f}" width="{size}" height="{size}" viewBox="{vb}">{inner}</svg>')

    def t(self, x, y, s, size=13, bold=False, fill=SUB, anchor="middle"):
        s = s.replace("&", "&amp;").replace("<", "&lt;")
        self.o.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{"bold" if bold else "normal"}" fill="{fill}" text-anchor="{anchor}">{s}</text>')

    def node(self, name, cx, cy, title, lines=(), size=64, dashed=False):
        """아이콘과 그 아래 이름(굵게), 역할(보통). dashed는 선택이거나 한 단계에만 있는 것."""
        if dashed:
            d = size + 12
            self.o.append(f'<rect x="{cx - d / 2:.1f}" y="{cy - d / 2:.1f}" width="{d}" height="{d}" fill="none" stroke="{GREY}" stroke-width="1.5" stroke-dasharray="5 4"/>')
        self.icon(name, cx, cy, size)
        y = cy + size / 2 + (24 if dashed else 18)
        self.t(cx, y, title, 13, True, INK)
        for i, ln in enumerate(lines):
            self.t(cx, y + 18 + i * 17, ln, 12)

    def group(self, x, y, w, h, title, stroke, gicon=None, dash=None, fill="none", tsize=14, tfill=None):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"{d}/>')
        tx = x + 10
        if gicon:
            self.icon(gicon, x + 16, y + 16, 32)
            tx = x + 40
        self.t(tx, y + 21, title, tsize, False, tfill or stroke, "start")

    def line(self, points, both=False, dash=None, arrow=True):
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
        me = ' marker-end="url(#ae)"' if arrow else ""
        ms = ' marker-start="url(#as)"' if both else ""
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.o.append(f'<polyline points="{pts}" fill="none" stroke="{INK}" stroke-width="1.6"{d}{me}{ms}/>')

    def num(self, x, y, n):
        self.o.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="12" fill="{INK}" stroke="#ffffff" stroke-width="2"/>')
        self.t(x, y + 4.5, str(n), 13 if n < 10 else 11, True, "#ffffff")

    def title(self, title, subtitle):
        self.t(40, 56, title, 28, True, INK, "start")
        self.t(40, 90, subtitle, 15, False, SUB, "start")

    def legend(self, steps, y0, cols=1, size=15, gap=36, col_w=985):
        rows = -(-len(steps) // cols)
        for i, s in enumerate(steps):
            col, row = divmod(i, rows)
            x, y = 60 + col * col_w, y0 + row * gap
            self.num(x, y, i + 1)
            self.t(x + 24, y + 5, s, size, False, INK, "start")

    def save(self, path):
        self.o.append("</svg>")
        Path(path).write_text("\n".join(self.o) + "\n", encoding="utf-8")
