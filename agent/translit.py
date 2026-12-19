"""Devanagari -> Roman Hindi, so speech recognised in Hindi ("कल कर दूंगा") reaches the agent's rules in the same
Roman script they are written for ("kal kar dunga").

Common words come from a small dictionary (the spellings the agent's rules expect); anything else goes through a
simple letter-by-letter conversion with schwa deletion. Text without Devanagari is returned unchanged.
"""
from __future__ import annotations
import re

WORDS = {
    "नहीं": "nahi", "नही": "nahi", "ना": "na", "हाँ": "haan", "हां": "haan", "हा": "haan", "जी": "ji", "हाँजी": "haanji",
    "कल": "kal", "परसों": "parso", "परसो": "parso", "आज": "aaj", "अभी": "abhi", "बस": "bas", "तारीख": "tareekh",
    "तारीख़": "tareekh", "ठीक": "theek", "है": "hai", "हैं": "hain", "मैं": "main", "सही": "sahi", "पक्का": "pakka",
    "दूंगा": "dunga", "दूँगा": "dunga", "दूंगी": "dungi", "दूँगी": "dungi", "करूंगा": "karunga", "करूँगा": "karunga",
    "करूंगी": "karungi", "करूँगी": "karungi", "कर": "kar", "दो": "do", "दीजिए": "dijiye", "दीजिये": "dijiye",
    "एक": "ek", "तीन": "teen", "चार": "chaar", "पांच": "paanch", "पाँच": "paanch", "छह": "chhe", "छः": "chhe",
    "सात": "saat", "आठ": "aath", "नौ": "nau", "दस": "das", "बीस": "bees", "तीस": "tees",
    "सोमवार": "somvaar", "मंगलवार": "mangalvaar", "बुधवार": "budhvaar", "गुरुवार": "guruvaar",
    "शुक्रवार": "shukravaar", "शनिवार": "shanivaar", "रविवार": "ravivaar", "इतवार": "itvaar",
    "पत्नी": "patni", "बीवी": "biwi", "वाइफ": "wife", "पति": "pati", "हस्बैंड": "husband", "भाई": "bhai",
    "बहन": "behen", "बेटा": "beta", "बेटी": "beti", "पापा": "papa", "मम्मी": "mummy", "दोस्त": "dost",
    "घर": "ghar", "पुलिस": "police", "सिबिल": "cibil", "नौकरी": "naukri", "अस्पताल": "aspatal",
    "हॉस्पिटल": "hospital", "हॉस्पिटल": "hospital", "बीमार": "bimar", "बाय": "bye", "धन्यवाद": "dhanyavaad",
    "शुक्रिया": "shukriya", "गलत": "galat", "ग़लत": "galat", "नंबर": "number", "लिंक": "link", "भेज": "bhej",
    "भेजो": "bhejo", "पेमेंट": "payment", "सैलरी": "salary", "कॉल": "call", "फोन": "phone", "फ़ोन": "phone",
    "बाद": "baad", "में": "mein", "उनकी": "unki", "उनका": "unka", "उनके": "unke", "वो": "vo", "वह": "vah",
    "बोल": "bol", "बोलो": "bolo", "बोलिए": "boliye", "बोलिये": "boliye", "रहा": "raha", "रही": "rahi",
    "रहे": "rahe", "हूं": "hoon", "हूँ": "hoon", "चली": "chali", "गई": "gayi", "गयी": "gayi", "गया": "gaya",
    "किया": "kiya", "था": "tha", "थी": "thi", "दिया": "diya", "पहले": "pehle", "कौन": "kaun", "क्या": "kya",
    "आप": "aap", "मुझे": "mujhe", "हम": "hum", "तक": "tak", "को": "ko", "का": "ka", "की": "ki", "के": "ke",
    "से": "se", "पर": "par", "और": "aur", "भी": "bhi", "तो": "to", "हो": "ho", "गा": "ga", "पैसे": "paise",
    "पैसा": "paisa", "इंसान": "insaan", "ऑफिसर": "officer", "मैनेजर": "manager", "बात": "baat",
    # English words that Chrome writes in Devanagari when the mic is set to Hindi
    "यस": "yes", "येस": "yes", "यश": "yes", "नो": "no", "ओके": "okay", "ओके।": "okay", "हेलो": "hello", "हैलो": "hello",
    "हलो": "hello", "थैंक": "thank", "थैंक्स": "thanks", "थैंक्यू": "thank you", "यू": "you", "सॉरी": "sorry",
    "प्लीज": "please", "प्लीज़": "please", "स्पीकिंग": "speaking", "राइट": "right", "करेक्ट": "correct", "डन": "done",
    "बाय": "bye", "ईएमआई": "emi", "लोन": "loan", "अमाउंट": "amount", "रॉन्ग": "wrong", "टुमारो": "tomorrow",
    "टुडे": "today", "मंडे": "monday", "ट्यूजडे": "tuesday", "वेडनेसडे": "wednesday", "थर्सडे": "thursday",
    "फ्राइडे": "friday", "सैटरडे": "saturday", "संडे": "sunday", "बैंक": "bank", "ऐप": "app", "यूपीआई": "upi",
    "मैच": "match", "क्रिकेट": "cricket", "मौसम": "mausam", "फिल्म": "film", "फ़िल्म": "film", "मूवी": "movie",
    "गाना": "gaana", "जोक": "joke", "न्यूज़": "news", "न्यूज": "news", "गेम": "game", "आधा": "aadha", "हाफ": "half",
    "शाम": "shaam", "सुबह": "subah", "दोपहर": "dopahar", "रात": "raat", "बजे": "baje", "बाद": "baad",
    # common Hindi words (spellings the agent's rules expect)
    "आपकी": "aapki", "आपका": "aapka", "आपके": "aapke", "मेरी": "meri", "मेरा": "mera", "मेरे": "mere",
    "रहे": "rahe", "सकते": "sakte", "सकती": "sakti", "सकता": "sakta", "करेंगे": "karenge", "करना": "karna",
    "करो": "karo", "कीजिए": "kijiye", "हाँजी": "haanji", "हांजी": "haanji", "जीहाँ": "ji haan", "ठीक": "theek",
    "चलो": "chalo", "अच्छा": "accha", "समझ": "samajh", "बताइए": "bataiye", "बताओ": "batao", "कितने": "kitne",
    "दिन": "din", "हफ्ते": "hafte", "महीने": "mahine", "सैलरी": "salary", "आएगी": "aayegi", "आएगा": "aayega",
}

VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
          "ऋ": "ri", "ऑ": "o", "ऍ": "e"}
MATRAS = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ृ": "ri",
          "ॉ": "o", "ॅ": "e"}
CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
        "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
        "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
        "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f"}
NUKTA = {"क": "क़", "ख": "ख़", "ग": "ग़", "ज": "ज़", "ड": "ड़", "ढ": "ढ़", "फ": "फ़"}
VIRAMA, ANUSVARA, CHANDRA, VISARGA, NUKTA_SIGN = "्", "ं", "ँ", "ः", "़"
DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def _word(w: str) -> str:
    if w in WORDS:
        return WORDS[w]
    # fold nukta combinations into single letters
    chars: list[str] = []
    for ch in w:
        if ch == NUKTA_SIGN and chars and chars[-1] in NUKTA:
            chars[-1] = NUKTA[chars[-1]]
        else:
            chars.append(ch)
    out: list[str] = []
    i, n = 0, len(chars)
    while i < n:
        ch = chars[i]
        if ch in CONS:
            out.append(CONS[ch])
            nxt = chars[i + 1] if i + 1 < n else ""
            if nxt in MATRAS:
                out.append(MATRAS[nxt])
                i += 1
            elif nxt == VIRAMA:
                i += 1
            else:
                # inherent 'a': dropped at the end of a word, and before a consonant that carries its own vowel
                after = chars[i + 2] if i + 2 < n else ""
                last = i == n - 1 or (nxt in (ANUSVARA, CHANDRA) and i + 1 == n - 1)
                medial_drop = i > 0 and nxt in CONS and after in MATRAS
                if not last and not medial_drop:
                    out.append("a")
        elif ch in VOWELS:
            out.append(VOWELS[ch])
        elif ch in MATRAS:
            out.append(MATRAS[ch])
        elif ch in (ANUSVARA, CHANDRA):
            out.append("n")
        elif ch == VISARGA:
            out.append("h")
        elif ch == VIRAMA:
            pass
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _norm(w: str) -> str:
    return w[:-2] + "i" if len(w) > 3 and w.endswith("ee") else w


def to_roman(text: str) -> str:
    """Convert any Devanagari words in text to Roman Hindi; leave everything else as it is."""
    if not text or not DEVANAGARI.search(text):
        return text
    text = text.translate(DIGITS).replace("।", ".")
    return re.sub(r"[\u0900-\u097F]+", lambda m: _norm(_word(m.group(0))), text)


if __name__ == "__main__":
    for s in ["हाँ जी, मैं ही हूँ", "आज नहीं हो पाएगा, कल कर दूंगा पक्का", "परसों तक कर दूंगा", "बीस तारीख को",
              "मैं उनकी पत्नी बोल रही हूँ", "मेरी नौकरी चली गई है", "नहीं बस", "शुक्रवार को कर दूंगा", "Okay thank you"]:
        print(f"{s}  ->  {to_roman(s)}")
