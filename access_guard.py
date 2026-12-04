"""표시된 인증 및 접근 제한 신호를 분류한다. 인증 해결이나 우회는 하지 않는다."""
import re

CAPTCHA_PATTERNS = (
    r'자동\s*입력\s*방지', r'자동\s*등록\s*방지', r'보안\s*문자',
    r'로봇이\s*아닙니다', r'사람인지\s*확인', r'캡차',
    r'verify\s+(?:that\s+)?you\s+are\s+(?:a\s+)?human',
    r'i[’\']?m\s+not\s+a\s+robot', r'complete\s+(?:the\s+)?captcha',
    r'checking\s+your\s+browser', r'verify\s+you\s+are\s+not\s+a\s+robot',
)
RESTRICTION_PATTERNS = (
    r'접근이\s*(?:차단|제한)되었', r'비정상적(?:인)?\s*접근',
    r'비정상적(?:인)?\s*(?:이용|예매|요청|트래픽)',
    r'(?:서비스|계정|회원)\s*(?:이용이?|접근이?)?\s*(?:일시\s*)?(?:제한|정지|차단)되었',
    r'(?:과도한|너무\s*많은)\s*(?:접속|요청|트래픽)',
    r'(?:매크로|자동화\s*프로그램|자동화\s*도구)\s*(?:사용이?\s*)?(?:감지|탐지|차단)되',
    r'접속이\s*(?:차단|제한)되었', r'이용이\s*(?:일시\s*)?(?:제한|정지|차단)되었',
    r'\btoo\s+many\s+requests\b', r'\baccess\s+denied\b',
    r'\b(?:request|account|access)\s+(?:has\s+been\s+|is\s+)?(?:blocked|suspended|restricted)\b',
    r'\brate\s+limit\s+exceeded\b', r'\b403\s+forbidden\b',
)


def classify_access_text(text: str) -> str | None:
    if any(re.search(pattern, text, re.IGNORECASE) for pattern in CAPTCHA_PATTERNS):
        return 'CAPTCHA 또는 추가 보안 인증 화면 감지'
    if any(re.search(pattern, text, re.IGNORECASE) for pattern in RESTRICTION_PATTERNS):
        return '비정상 접근 또는 계정/서비스 이용 제한 경고 감지'
    return None


# 렌더링된 입력/챌린지와 iframe만 검사한다. 보이지 않는 위젯과 단순 배지는 제외한다.
ACCESS_SNAPSHOT_SCRIPT = r"""() => {
    const visible = element => {
        const box = element.getBoundingClientRect();
        if (box.width <= 0 || box.height <= 0) return false;
        for (let node = element; node; node = node.parentElement) {
            const style = getComputedStyle(node);
            if (style.display === 'none' || style.visibility === 'hidden' ||
                style.visibility === 'collapse' || Number(style.opacity) === 0 || node.hidden) return false;
        }
        return true;
    };
    const selectors = [
        'iframe[src*="recaptcha/api2/anchor"]', 'iframe[src*="recaptcha/api2/bframe"]',
        'iframe[src*="recaptcha/enterprise/anchor"]', 'iframe[src*="recaptcha/enterprise/bframe"]',
        'iframe[src*="hcaptcha.com"]', 'iframe[src*="challenges.cloudflare.com"]',
        'iframe[title*="captcha" i]', 'iframe[title*="challenge" i]',
        'input[name*="captcha" i]', 'input[id*="captcha" i]',
        'img[src*="captcha" i]', 'img[alt*="captcha" i]', 'img[alt*="보안문자"]'
    ];
    const challenge = Array.from(document.querySelectorAll(selectors.join(','))).some(element => {
        if (!visible(element)) return false;
        if (element.tagName === 'IFRAME') {
            const box = element.getBoundingClientRect();
            // 작은 배지와 숨겨진 응답용 프레임은 인증 화면으로 간주하지 않는다.
            return box.width >= 40 && box.height >= 30 && !element.closest('.grecaptcha-badge');
        }
        return true;
    });
    return {text: document.body?.innerText || '', challenge};
}"""
