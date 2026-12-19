"""Roman Hindi / Hinglish -> Devanagari, only for the VOICE.

A Hindi voice (Edge "Swara", Chrome "Google हिन्दी", Windows "Kalpana") reads Devanagari like a native speaker but
mangles Roman letters ("kya aap" read as English). The screen keeps showing the Roman text; the voice gets this.

Every word in the agent's fixed Hindi/Hinglish lines is in the dictionary (checked by a test). Anything else, e.g. a
sentence from the AI model, goes through a simple letter-by-letter conversion that is good enough to be spoken.
English loanwords are written the way Hindi speakers write them (लोन, पेमेंट, ऑफिसर), which is how a Hindi voice
pronounces them naturally. Digits are left as digits: Hindi voices read "2,680" as "दो हज़ार छह सौ अस्सी".
"""
from __future__ import annotations
import re

WORDS = {
    # Hindi
    "aaj": "आज", "aane": "आने", "aap": "आप", "aapka": "आपका", "aapke": "आपके", "aapki": "आपकी", "aapko": "आपको",
    "aapse": "आपसे", "abhi": "अभी", "aur": "और", "baad": "बाद", "baar": "बार", "baare": "बारे", "baat": "बात",
    "badal": "बदल", "bahut": "बहुत", "bane": "बने", "bata": "बता", "batane": "बताने", "bol": "बोल", "chahein": "चाहें",
    "chahte": "चाहते", "chahti": "चाहती", "chuka": "चुका", "dekh": "देख", "dene": "देने", "der": "देर",
    "dhanyavaad": "धन्यवाद", "dikhne": "दिखने", "dilane": "दिलाने", "din": "दिन", "dobara": "दोबारा", "dukh": "दुख",
    "ek": "एक", "gaya": "गया", "haan": "हाँ", "hai": "है", "hain": "हैं", "hisaab": "हिसाब", "ho": "हो", "hone": "होने",
    "hoon": "हूँ", "hua": "हुआ", "hum": "हम", "humare": "हमारे", "humein": "हमें", "is": "इस", "ise": "इसे",
    "iske": "इसके", "jaankari": "जानकारी", "jaaye": "जाए", "ji": "जी", "jo": "जो", "jod": "जोड़", "ka": "का", "kab": "कब",
    "kabhi": "कभी", "kal": "कल", "kar": "कर", "karenge": "करेंगे", "karke": "करके", "karna": "करना", "karne": "करने",
    "karni": "करनी", "ke": "के", "ki": "की", "kijiye": "कीजिए", "kisi": "किसी", "kiya": "किया", "ko": "को", "koi": "कोई",
    "kripya": "कृपया", "kuch": "कुछ", "kya": "क्या", "lag": "लग", "lagta": "लगता", "lenge": "लेंगे", "leti": "लेती",
    "li": "ली", "liya": "लिया", "liye": "लिए", "loon": "लूँ", "maaf": "माफ़", "maafi": "माफ़ी", "maamla": "मामला",
    "maamle": "मामले", "madad": "मदद", "main": "मैं", "maine": "मैंने", "mein": "में", "meri": "मेरी", "mil": "मिल",
    "na": "न", "nahi": "नहीं", "namaste": "नमस्ते", "pa": "पा", "paas": "पास", "pahunchne": "पहुँचने", "par": "पर",
    "pareshani": "परेशानी", "parso": "परसों", "payenge": "पाएंगे", "poochungi": "पूछूंगी", "rahe": "रहे", "rahi": "रही",
    "rahiye": "रहिए", "rupaye": "रुपये", "saath": "साथ", "sahi": "सही", "sakta": "सकता", "sakte": "सकते",
    "sakti": "सकती", "samajhti": "समझती", "samay": "समय", "sampark": "संपर्क", "se": "से", "sirf": "सिर्फ़",
    "subah": "सुबह", "sunkar": "सुनकर", "tab": "तब", "tak": "तक", "tarah": "तरह", "thi": "थी", "thoda": "थोड़ा",
    "thodi": "थोड़ी", "toh": "तो", "unhi": "उन्हीं", "unse": "उनसे", "us": "उस", "ya": "या", "yaad": "याद", "yeh": "यह",
    "zaroor": "ज़रूर", "zaroorat": "ज़रूरत", "kaun": "कौन", "kahan": "कहाँ", "kyun": "क्यों", "ab": "अब",
    "chahiye": "चाहिए", "dijiye": "दीजिए", "bataiye": "बताइए", "theek": "ठीक", "accha": "अच्छा", "achha": "अच्छा",
    "mujhe": "मुझे", "aapne": "आपने", "hamesha": "हमेशा", "kitna": "कितना", "kitne": "कितने", "paise": "पैसे",
    "dena": "देना", "diya": "दिया", "gayi": "गई", "tha": "था", "the": "थे", "phir": "फिर", "fir": "फिर",
    "agar": "अगर", "lekin": "लेकिन", "par": "पर", "wapas": "वापस", "vapas": "वापस", "sath": "साथ",
    "jaldi": "जल्दी", "shaam": "शाम", "dopahar": "दोपहर", "raat": "रात", "minute": "मिनट", "baje": "बजे",
    "aapka": "आपका", "hoga": "होगा", "hogi": "होगी", "rakhiye": "रखिए", "suniye": "सुनिए", "dekhiye": "देखिए",
    # weekdays, months, days
    "somvaar": "सोमवार", "mangalvaar": "मंगलवार", "budhvaar": "बुधवार", "guruvaar": "गुरुवार",
    "shukravaar": "शुक्रवार", "shanivaar": "शनिवार", "ravivaar": "रविवार",
    "january": "जनवरी", "february": "फ़रवरी", "march": "मार्च", "april": "अप्रैल", "may": "मई", "june": "जून",
    "july": "जुलाई", "august": "अगस्त", "september": "सितंबर", "october": "अक्टूबर", "november": "नवंबर",
    "december": "दिसंबर",
    # English loanwords, written the way Hindi speakers say them
    "account": "अकाउंट", "amount": "अमाउंट", "assistant": "असिस्टेंट", "automated": "ऑटोमेटेड", "bye": "बाय",
    "call": "कॉल", "change": "चेंज", "charges": "चार्जेस", "confirm": "कन्फ़र्म", "connect": "कनेक्ट",
    "contact": "कॉन्टैक्ट", "date": "डेट", "details": "डिटेल्स", "discuss": "डिस्कस", "due": "ड्यू", "emi": "ईएमआई",
    "finance": "फ़ाइनेंस", "halcyon": "हैल्सियन", "hello": "हैलो", "help": "हेल्प", "line": "लाइन", "loan": "लोन",
    "matter": "मैटर", "morning": "मॉर्निंग", "note": "नोट", "number": "नंबर", "officer": "ऑफ़िसर",
    "options": "ऑप्शंस", "overdue": "ओवरड्यू", "pay": "पे", "payment": "पेमेंट", "personal": "पर्सनल",
    "please": "प्लीज़", "record": "रिकॉर्ड", "reflect": "रिफ़्लेक्ट", "registered": "रजिस्टर्ड", "reminder": "रिमाइंडर",
    "request": "रिक्वेस्ट", "sorry": "सॉरी", "sure": "श्योर", "thank": "थैंक", "you": "यू", "time": "टाइम",
    "trouble": "ट्रबल", "two-wheeler": "टू-व्हीलर", "two": "टू", "wheeler": "व्हीलर", "verify": "वेरिफ़ाई",
    "virtual": "वर्चुअल", "waiver": "वेवर", "link": "लिंक", "sms": "एसएमएस", "upi": "यूपीआई", "app": "ऐप",
    "online": "ऑनलाइन", "bank": "बैंक", "ok": "ओके", "okay": "ओके", "hi": "हाय", "salary": "सैलरी",
    "hindi": "हिंदी", "hinglish": "हिंग्लिश", "english": "इंग्लिश", "rupees": "रुपये", "credit": "क्रेडिट",
    "manager": "मैनेजर", "team": "टीम", "message": "मैसेज", "phone": "फ़ोन", "mobile": "मोबाइल",
    "aate": "आते", "beech": "बीच", "boliye": "बोलिए", "denge": "देंगे", "dila": "दिला", "jab": "जब", "juda": "जुड़ा",
    "karun": "करूँ", "karungi": "करूँगी", "kis": "किस", "paayi": "पाई", "related": "रिलेटेड", "samajh": "समझ",
    "sawaal": "सवाल", "poore": "पूरे", "partial": "पार्शियल", "usi": "उसी", "done": "डन", "case": "केस", "insurance": "इंश्योरेंस", "chori": "चोरी", "accident": "एक्सीडेंट", "bike": "बाइक",
    "promise": "प्रॉमिस", "check": "चेक", "letter": "लेटर", "statement": "स्टेटमेंट", "late": "लेट", "fee": "फ़ी",
    # common names (the demo customers and frequent Indian names)
    "sunil": "सुनील", "kumar": "कुमार", "sharma": "शर्मा", "rohit": "रोहित", "amit": "अमित", "joshi": "जोशी",
    "rajesh": "राजेश", "yadav": "यादव", "manoj": "मनोज", "patil": "पाटिल", "imran": "इमरान", "khan": "ख़ान",
    "kavita": "कविता", "priya": "प्रिया", "nair": "नायर", "neha": "नेहा", "singh": "सिंह", "ankit": "अंकित",
    "verma": "वर्मा", "ramesh": "रमेश", "gupta": "गुप्ता", "sanjay": "संजय", "mehta": "मेहता", "vikram": "विक्रम",
    "rao": "राव", "arjun": "अर्जुन", "das": "दास", "meena": "मीना", "kumari": "कुमारी", "tejas": "तेजस",
    "rahul": "राहुल", "pooja": "पूजा", "anjali": "अंजलि", "suresh": "सुरेश", "mahesh": "महेश", "deepak": "दीपक",
    "ravi": "रवि", "anil": "अनिल", "vijay": "विजय", "kiran": "किरण", "nagmote": "नागमोते",
}

# ---------------------------------------------------------------- fallback: letters -> Devanagari
VOWEL_SIGN = [("aa", "ा"), ("ai", "ै"), ("au", "ौ"), ("ee", "ी"), ("ii", "ी"), ("oo", "ू"), ("uu", "ू"),
              ("a", ""), ("i", "ि"), ("u", "ु"), ("e", "े"), ("o", "ो")]
VOWEL_FULL = [("aa", "आ"), ("ai", "ऐ"), ("au", "औ"), ("ee", "ई"), ("ii", "ई"), ("oo", "ऊ"), ("uu", "ऊ"),
              ("a", "अ"), ("i", "इ"), ("u", "उ"), ("e", "ए"), ("o", "ओ")]
CONS = [("chh", "छ"), ("kh", "ख"), ("gh", "घ"), ("ch", "च"), ("jh", "झ"), ("th", "थ"), ("dh", "ध"), ("ph", "फ"),
        ("bh", "भ"), ("sh", "श"), ("k", "क"), ("g", "ग"), ("c", "क"), ("j", "ज"), ("t", "त"), ("d", "द"), ("n", "न"),
        ("p", "प"), ("f", "फ़"), ("b", "ब"), ("m", "म"), ("y", "य"), ("r", "र"), ("l", "ल"), ("v", "व"), ("w", "व"),
        ("s", "स"), ("h", "ह"), ("z", "ज़"), ("q", "क"), ("x", "क्स")]
VIRAMA = "्"


def _match(table, s, i):
    for k, v in table:
        if s.startswith(k, i):
            return k, v
    return None, None


def _letters(w: str) -> str:
    out, i, n, prev_cons = [], 0, len(w), False
    while i < n:
        k, v = _match(CONS, w, i)
        if k:
            if prev_cons:
                out.append(VIRAMA)                      # consonant cluster
            out.append(v)
            i += len(k)
            vk, vv = _match(VOWEL_SIGN, w, i)
            if vk:
                out.append(vv)
                i += len(vk)
                prev_cons = False
            else:
                prev_cons = True
            continue
        vk, vv = _match(VOWEL_FULL, w, i)
        if vk:
            # a nasal 'n' before another consonant becomes anusvara (e.g. "pandrah" -> पंद्रह handled roughly)
            out.append(vv)
            i += len(vk)
            prev_cons = False
            continue
        out.append(w[i])
        i += 1
        prev_cons = False
    return "".join(out)


def to_devanagari(text: str) -> str:
    """Convert Roman Hindi/Hinglish to Devanagari for a Hindi voice. Punctuation and digits are kept."""
    def word(m):
        w = m.group(0)
        lw = w.lower()
        if lw in WORDS:
            return WORDS[lw]
        if lw.isdigit():
            return w
        return _letters(lw)
    def clock(m):
        h, mi, pm = int(m.group(1)), m.group(2), m.group(3).lower() == "pm"
        part = "सुबह" if not pm else ("दोपहर" if h == 12 or h < 4 else "शाम" if h < 7 else "रात")
        return f"{part} {h} बजकर" + ("" if mi == "00" else f" {int(mi)} मिनट")
    text = re.sub(r"\b(\d{1,2}):(\d{2})\s?(am|pm)\b", clock, text.replace("₹", ""), flags=re.I)
    return re.sub(r"[A-Za-z][A-Za-z'-]*", word, text)


if __name__ == "__main__":
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for s in ["Namaste, kya meri baat Sunil Kumar ji se ho rahi hai?",
              "Dhanyavaad. Main Halcyon Finance ki virtual assistant bol rahi hoon, aapke two-wheeler loan ki EMI ke baare mein. Aapke 2,680 rupaye overdue hain. Kya aap aaj payment kar payenge?",
              "Main confirm kar leti hoon: aap kal, Budhvaar, 28 October ko 2,680 rupaye pay karenge. Sahi hai?"]:
        print(to_devanagari(s))
