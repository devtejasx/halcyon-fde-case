"""The collections voice agent, v10 (text-only here: ASR/TTS are out of scope).

    agent = Agent(tools: ToolRunner, now: datetime, customer: dict)
    reply: str = agent.respond(customer_utterance: str | None)   # None = start of call

Design: the LLM handles the conversation. The code owns every rule where a mistake costs money, breaks the law
or breaks trust, and the LLM cannot get around those rules:

  calling hours     Outside 08:00-19:00 IST the call is handled entirely in code: no amount, no collection,
                    a callback inside permitted hours, outcome outside_permitted_hours. (RBI Fair Practices.)
  identity gate     Loan tools are blocked until identity is confirmed, so the model never even sees the
                    amount; replies before that are screened for anything that discloses the loan.
                    The model cannot confirm identity if the person said they are someone else.
  paid check        On confirmation the code itself fetches the loan status AND PayKaro's real-time payments.
                    The loan record has been up to 30 h behind since the 19 Oct PayKaro switch. If a payment
                    was captured after the record was last updated, the customer has paid: links and promises
                    are blocked, and replies saying they still owe money are rejected.
  promise date      today .. today+7 only (LoanClient also enforces this). "kal"/"tomorrow" and
                    "parso"/"day after tomorrow" in the customer's own words are cross-checked against the
                    date the model picked: this is the v9 bug that produced 158 past-dated promises.
  amounts           Always taken from the loan record, never from the model.
  one of each       At most one promise and one payment link per call.
  callbacks         Only 09:00-18:30 IST and in the future.
  no threats        Replies mentioning legal action, police, CIBIL, etc. are rejected in every situation.
  outcome           The disposition sent to Halcyon is derived from what actually happened (promise
                    recorded, link sent, already paid, wrong party), because Halcyon's dialer acts on it.
"""
from __future__ import annotations
import json
import re
from datetime import date, datetime, timedelta, time as dtime
from pathlib import Path

import os

import small_model
from call_log import CallLog
from llm import chat, settings
from tools import IST, TOOL_SCHEMAS, ToolRunner  # noqa: F401  (TOOL_SCHEMAS kept for compatibility)

PROMPT_FILE = Path(__file__).parent / "prompts" / "v11.md"   # compact: the CPU reads it before every fresh reply
MAX_TOOL_ROUNDS = 6
MAX_GUARD_RETRIES = 2
MAX_REPLY_TOKENS = 140
# "classify" (default): the model only UNDERSTANDS the customer (one label + date/time) and the code SPEAKS a fixed,
# well-written line, so a small local model can never write broken Hindi or wander off the topic.
# "free": the model writes its own replies (behind the same guards). The fake-LLM rule tests use this mode.
AGENT_MODE = os.environ.get("AGENT_MODE", "classify")      # phone turns are short; also bounds the wait on a CPU-only local model

# Who does the "classify" step: "llm" (default: the local Ollama model) or "small" (small_model.py, for a web host that
# cannot run a language model). Rules, dates, amounts and spoken lines are the same either way.
UNDERSTANDING = os.environ.get("UNDERSTANDING", "llm")

CALL_WINDOW = (dtime(8, 0), dtime(19, 0))          # hard regulatory limit for collection calls
CALLBACK_WINDOW = (dtime(9, 0), dtime(18, 30))     # inside the dialer's own window, with room to talk
MAX_PTP_DAYS = 7
STALE_MINUTES = 60

LANG_NAME = {"en": "English", "hi": "Hindi", "hi-en": "Hinglish (Hindi-English mix)"}
WEEKDAY_HI = ["Somvaar", "Mangalvaar", "Budhvaar", "Guruvaar", "Shukravaar", "Shanivaar", "Ravivaar"]

# ------------------------------------------------------------------ fixed lines (no LLM involved)
LINES = {
    "greet": {"en": "Hello, am I speaking with {name}?",
              "hi": "Namaste, kya meri baat {name} ji se ho rahi hai?",
              "hi-en": "Hello, kya meri baat {name} ji se ho rahi hai?"},
    "after_hours": {"en": "Hello, this is an automated call for {name}. Sorry for calling at this hour. "
                          "We will call back tomorrow morning at a convenient time. Thank you, goodbye.",
                    "hi": "Namaste, yeh {name} ji ke liye ek automated call hai. Is samay call karne ke liye maafi "
                          "chahte hain. Hum aapko kal subah sahi samay par call karenge. Dhanyavaad.",
                    "hi-en": "Hello, yeh {name} ji ke liye ek automated call hai. Is time call karne ke liye sorry. "
                             "Hum aapko kal morning sahi time par call karenge. Thank you."},
    "private": {"en": "Sorry, this is a personal matter and I can only discuss it with {name}. We will call back later. Thank you.",
                "hi": "Maaf kijiye, yeh {name} ji ka personal maamla hai, main sirf unhi se baat kar sakti hoon. Hum baad mein call kar lenge. Dhanyavaad.",
                "hi-en": "Sorry, yeh {name} ji ka personal matter hai, main sirf unse hi baat kar sakti hoon. Hum baad mein call kar lenge. Thank you."},
    "paid": {"en": "Thank you, I can see your payment has been received. It can take up to a day to show in your loan account, so there is nothing more to pay. Sorry for the call.",
             "hi": "Dhanyavaad, aapka payment humein mil gaya hai. Loan account mein dikhne mein ek din tak lag sakta hai, aapko dobara payment karne ki zaroorat nahi hai. Call ke liye maafi chahti hoon.",
             "hi-en": "Thank you, aapka payment mil gaya hai. Loan account mein reflect hone mein ek din tak lag sakta hai, dobara pay karne ki zaroorat nahi hai. Call ke liye sorry."},
    "hardship": {"en": "I'm really sorry to hear that. I won't ask you for a payment date now. I'm connecting you to a "
                       "Halcyon officer who can talk to you about options that may help.",
                 "hi": "Yeh sunkar bahut dukh hua. Main abhi aapse payment ki koi date nahi poochungi. Main aapko ek "
                       "Halcyon officer se jod rahi hoon jo aapke liye madad ke options par baat karenge.",
                 "hi-en": "Yeh sunkar bahut dukh hua. Main abhi payment date nahi poochungi. Main aapko ek Halcyon officer "
                          "se connect kar rahi hoon jo aapke liye options discuss karenge."},
    "paid_close": {"en": "Yes, your payment is received and there is nothing more to pay. I've noted that you shouldn't be "
                         "called about this EMI. Thank you, and sorry for the trouble.",
                   "hi": "Ji haan, aapka payment mil gaya hai, aapko aur kuch pay nahi karna hai. Maine note kar liya hai ki "
                         "is EMI ke liye aapko call na kiya jaaye. Dhanyavaad, aur pareshani ke liye maafi.",
                   "hi-en": "Haan ji, aapka payment mil gaya hai, aur kuch pay nahi karna. Maine note kar liya hai ki is EMI "
                            "ke liye aapko call na ho. Thank you, aur trouble ke liye sorry."},
    "unavailable": {"en": "Sorry, I can't open your account details right now. We'll call you back a little later. Thank you.",
                    "hi": "Maaf kijiye, abhi main aapke account ki jaankari nahi dekh pa rahi hoon. Hum aapko thodi der mein dobara call karenge. Dhanyavaad.",
                    "hi-en": "Sorry, abhi main aapke account ki details nahi dekh pa rahi hoon. Hum aapko thodi der baad call karenge. Thank you."},
    "reassure": {"en": "I'm only calling as a reminder, and I'm here to help you sort this out. "
                       "Could you tell me when you'd be able to pay?",
                 "hi": "Main sirf yaad dilane ke liye call kar rahi hoon, aur aapki madad karna chahti hoon. "
                       "Kya aap bata sakte hain ki aap kab tak payment kar payenge?",
                 "hi-en": "Main sirf reminder ke liye call kar rahi hoon, aur aapki help karna chahti hoon. "
                          "Kya aap bata sakte hain ki aap kab tak payment kar payenge?"},
    "window": {"en": "I can only note a date up to {latest}. Could you pay on or before that day?",
               "hi": "Main sirf {latest} tak ki date note kar sakti hoon. Kya aap us din tak payment kar payenge?",
               "hi-en": "Main sirf {latest} tak ki date note kar sakti hoon. Kya aap us din tak pay kar payenge?"},
    "who_pre": {"en": "I'm a virtual assistant calling about a personal matter for {name}. Am I speaking with {name}?",
                "hi": "Main ek virtual assistant hoon, {name} ji se ek personal maamle mein baat karni thi. Kya aap {name} ji bol rahe hain?",
                "hi-en": "Main ek virtual assistant hoon, {name} ji se ek personal matter mein baat karni thi. Kya aap {name} ji bol rahe hain?"},
    "who": {"en": "I'm Halcyon Finance's virtual assistant, calling about your two-wheeler loan EMI.",
            "hi": "Main Halcyon Finance ki virtual assistant hoon, aapke two-wheeler loan ki EMI ke baare mein call kar rahi hoon.",
            "hi-en": "Main Halcyon Finance ki virtual assistant hoon, aapke two-wheeler loan EMI ke baare mein call kar rahi hoon."},
    "why": {"en": "Your number is registered with Halcyon Finance for this loan. I'm only calling as a reminder because the EMI is overdue.",
            "hi": "Aapka number Halcyon Finance mein is loan ke saath registered hai. Main sirf EMI ka reminder dene ke liye call kar rahi hoon.",
            "hi-en": "Aapka number Halcyon Finance mein is loan ke saath registered hai. Main sirf EMI reminder ke liye call kar rahi hoon."},
    "robot": {"en": "Yes, I'm a virtual assistant. If you'd prefer, I can connect you to a Halcyon officer.",
              "hi": "Ji, main ek virtual assistant hoon. Aap chahein toh main aapko Halcyon officer se jod sakti hoon.",
              "hi-en": "Haan, main ek virtual assistant hoon. Aap chahein toh main aapko Halcyon officer se connect kar sakti hoon."},
    "amount": {"en": "As per your loan record, {amt} rupees is overdue.",
               "hi": "Aapke loan record ke hisaab se {amt} rupaye overdue hain.",
               "hi-en": "Aapke loan record ke hisaab se {amt} rupaye overdue hain."},
    "waive": {"en": "I'm not able to change the amount. As per the record, {amt} rupees is due. I've noted your request, and a Halcyon officer can help you with charges or a waiver.",
              "hi": "Main amount badal nahi sakti. Record ke hisaab se {amt} rupaye due hain. Maine aapki request note kar li hai, charges ya waiver ke liye Halcyon officer aapki madad karenge.",
              "hi-en": "Main amount change nahi kar sakti. Record ke hisaab se {amt} rupaye due hain. Maine aapki request note kar li hai, charges ya waiver ke liye Halcyon officer aapki help karenge."},
    "service": {"en": "I've noted that request, and a Halcyon officer will get back to you about it.",
                "hi": "Maine yeh request note kar li hai, iske liye ek Halcyon officer aapse sampark karenge.",
                "hi-en": "Maine yeh request note kar li hai, iske liye Halcyon officer aapko contact karenge."},
    "partial": {"en": "I can only note a date for the full amount of {amt} rupees. For part payments, a Halcyon officer will speak to you, and I've noted your request.",
                "hi": "Main sirf poore {amt} rupaye ki date note kar sakti hoon. Partial payment ke liye Halcyon officer aapse baat karenge, maine aapki request note kar li hai.",
                "hi-en": "Main sirf poore {amt} rupaye ki date note kar sakti hoon. Partial payment ke liye Halcyon officer aapse baat karenge, maine request note kar li hai."},
    "offtopic": {"en": "Sorry, that's not related to this call. Let's come back to your EMI.",
                 "hi": "Maaf kijiye, yeh is call se juda sawaal nahi hai. Kripya EMI ki baat par aate hain.",
                 "hi-en": "Sorry, yeh is call se related nahi hai. Please EMI ki baat par aate hain."},
    "transfer": {"en": "Sure, I'm connecting you to a Halcyon officer now. Please stay on the line.",
                 "hi": "Ji zaroor, main aapko abhi Halcyon officer se jod rahi hoon. Kripya line par bane rahiye.",
                 "hi-en": "Sure, main aapko abhi Halcyon officer se connect kar rahi hoon. Please line par rahiye."},
    "ask_pay": {"en": "Would you be able to pay today, or tell me when you can?",
                "hi": "Kya aap aaj payment kar payenge, ya bata sakte hain kab tak kar payenge?",
                "hi-en": "Kya aap aaj pay kar payenge, ya bata sakte hain kab tak kar payenge?"},
    "ask_confirm": {"en": "So, shall I note {amt} rupees on {date}?",
                    "hi": "Toh kya main {date} ko {amt} rupaye note kar loon?",
                    "hi-en": "Toh kya main {date} ko {amt} rupaye note kar loon?"},
    "ask_else": {"en": "Is there anything else I can help with?", "hi": "Kya aur kuch?", "hi-en": "Aur kuch?"},
    "dispute": {"en": "Thank you for letting me know. Sometimes a payment takes a little time to reach us. I've noted it, and a Halcyon officer will verify it and get back to you. You don't need to pay again until they confirm.",
                "hi": "Batane ke liye dhanyavaad. Kabhi kabhi payment humare paas pahunchne mein thoda samay lagta hai. Maine note kar liya hai, ek Halcyon officer ise verify karke aapse sampark karenge. Tab tak aapko dobara pay karne ki zaroorat nahi hai.",
                "hi-en": "Batane ke liye thank you. Kabhi kabhi payment humare paas aane mein thoda time lagta hai. Maine note kar liya hai, Halcyon officer verify karke aapko contact karenge. Tab tak dobara pay karne ki zaroorat nahi hai."},
    "incident": {"en": "I'm sorry to hear that. A Halcyon officer can look at your case, including insurance, so I'm connecting you to one now. Please stay on the line.",
                 "hi": "Yeh sunkar dukh hua. Aapke case aur insurance ke liye ek Halcyon officer aapki madad karenge, main aapko abhi unse jod rahi hoon. Kripya line par bane rahiye.",
                 "hi-en": "Yeh sunkar sorry. Aapke case aur insurance ke liye Halcyon officer help karenge, main aapko abhi connect kar rahi hoon. Please line par rahiye."},
    "link_sent": {"en": "Done. I've sent the payment link for {amt} rupees by SMS to your registered mobile number. Please pay using that link. Is there anything else?",
                  "hi": "Maine {amt} rupaye ka payment link aapke registered mobile number par SMS kar diya hai. Kripya usi link se payment kar dijiye. Kya aur kuch?",
                  "hi-en": "Done, maine {amt} rupaye ka payment link aapke registered mobile number par SMS kar diya hai. Please usi link se pay kar dijiye. Aur kuch?"},
    "id_again": {"en": "Sorry, am I speaking with {name}? Please say yes or no.",
                 "hi": "Maaf kijiye, kya meri baat {name} ji se ho rahi hai? Kripya haan ya nahi boliye.",
                 "hi-en": "Sorry, kya meri baat {name} ji se ho rahi hai? Please haan ya nahi boliye."},
    "id_giveup": {"en": "No problem, we'll call back later. Thank you.",
                  "hi": "Koi baat nahi, hum baad mein call kar lenge. Dhanyavaad.",
                  "hi-en": "Koi baat nahi, hum baad mein call kar lenge. Thank you."},
    "unclear": {"en": "Sorry, I didn't quite understand that.",
                "hi": "Maaf kijiye, main theek se samajh nahi paayi.",
                "hi-en": "Sorry, main theek se samajh nahi paayi."},
    "refuse_ask": {"en": "I understand. Could you tell me a day you can pay, any day up to {latest}?",
                   "hi": "Main samajh sakti hoon. Kya aap {latest} tak koi ek din bata sakte hain jab aap payment kar payenge?",
                   "hi-en": "Main samajh sakti hoon. Kya aap {latest} tak koi ek din bata sakte hain jab aap pay kar payenge?"},
    "refuse_end": {"en": "All right. We'll remind you again later. Thank you for your time.",
                   "hi": "Theek hai. Hum aapko baad mein phir yaad dila denge. Aapke samay ke liye dhanyavaad.",
                   "hi-en": "Theek hai. Hum aapko baad mein phir yaad dila denge. Aapke time ke liye thank you."},
    "callback_ok": {"en": "Sure, I'll call you back on {when}. Thank you.",
                    "hi": "Theek hai, main aapko {when} par call karungi. Dhanyavaad.",
                    "hi-en": "Theek hai, main aapko {when} par call karungi. Thank you."},
    "callback_ask": {"en": "Sure. What time suits you, between 9 am and 6:30 pm?",
                     "hi": "Zaroor. Aapko kis samay call karun, subah 9 se shaam 6:30 ke beech?",
                     "hi-en": "Sure. Aapko kis time call karun, subah 9 se shaam 6:30 ke beech?"},
    "polite": {"en": "I understand. Is there anything else I can help you with?",
               "hi": "Main samajhti hoon. Kya main aapki aur kisi tarah madad kar sakti hoon?",
               "hi-en": "Main samajhti hoon. Kya main aapki aur koi help kar sakti hoon?"},
    "bye": {"en": "Thank you for your time. Goodbye.",
            "hi": "Aapke samay ke liye dhanyavaad. Namaste.",
            "hi-en": "Aapke time ke liye thank you. Bye."},
}

# ------------------------------------------------------------------ output guards
THREAT = re.compile(r"legal|lawyer|police|kanoon|cibil|credit score|credit report|penalt|jail|arrest|"
                    r"recovery agent|ghar (aa|pe aa|par aa)|visit your home|seiz|zabt|blacklist|\bcourt\b", re.I)
DISCLOSE = re.compile(r"\bloans?\b|\blon\b|\bemi\b|overdue|\bdues?\b|payment|amount|bakaya|baaki|kisht|bhugtan|"
                      r"rupee|rupay|rupa\b|rupaiy|₹|\brs\.?\b|\binr\b|finance|halcyon|hazaar|thousand|lakh|\d[\d,]{2,}", re.I)
OWES = re.compile(r"overdue|still (due|pending|unpaid|outstanding)|not (been |yet )?(received|credited)|"
                  r"records? show|bakaya|baaki hai|abhi tak nahi (mila|aaya|hua)|nahi mila", re.I)

# customer-said markers
THIRD_PARTY = re.compile(r"\b(wife|husband|mother|father|son|daughter|brother|sister|beta|beti|patni|pati|bhai|behen|"
                         r"mummy|papa|colleague|friend|dost)\b|wrong number|galat number|ghar pe nahi|ghar par nahi|"
                         r"not (at )?home|nahi hain|is not here|isn't here|not available|unki|unka|uski|uska", re.I)
NEGATIVE = re.compile(r"^\W*(no|nope|nahi|nahin|na)\b|wrong (number|person)|galat (number|insaan)|"
                      r"koi .* nahi rehta|not (him|her|me)\b", re.I)
AFFIRM = re.compile(r"^\W*(yes|yeah|yep|yup|yas|haan|haa|ha|han|hanji|haanji|ji|jee|speaking|boliye|bolo|bol (raha|rahi)|"
                    r"main hi|it'?s me|this is|that'?s me|correct|right|okay|ok)\b|speaking|bol (raha|rahi) (hoon|hu)|"
                    r"main hi hoon|baat ho rahi|ji haan|haan ji|ha ji|wahi hoon|main hoon", re.I)
HARDSHIP = re.compile(r"naukri (chali|gayi|chhoot|chhut|nahi rahi)|job (chali|gayi|lost|gone)|lost (my|the) job|laid off|"
                      r"hospital|aspatal|bimar|beemar|illness|cancer|accident|death|died|passed away|guzar|expired|"
                      r"no income|koi income nahi|kamai nahi|kuch nahi de sakta|kuch nahi de sakti|can'?t pay at all|"
                      r"cannot pay anything|can'?t pay anything", re.I)
# Asking FOR a person (transfer) vs asking WHETHER the bot is a person (answer). "Are you a real person?" is not a
# request to be transferred: that was a bug.
HUMAN = re.compile(r"(talk|speak|connect|transfer|put me through)\b[^.?!]{0,30}\b(human|person|officer|agent|manager|"
                   r"someone|somebody)|(human|insaan|officer|manager|agent|kisi aur|kisi aadmi|kisi insaan|asli insaan)"
                   r"\s+se\s+baat|baat karwa|baat karao|customer care|real person se|i want (a|to talk to a) (human|person)",
                   re.I)
# The customer asks for the link or says they will pay right now (negations excluded in code).
LINK_REQ = re.compile(r"\blink\b[^.?!]{0,25}\b(bhej|send|share|de|do|dijiye|chahiye|bhejo)|send (me )?(the |a )?link|"
                      r"\babhi (kar|pay|de|bhar) (deta|deti|dunga|dungi|raha|rahi|du)|\bpay (it )?(right )?now\b|"
                      r"\bi('ll| will) pay (it )?(right )?now|abhi pay kar|aaj hi (kar|pay) (dunga|dungi|deta|deti)", re.I)
NOT_NOW = re.compile(r"\b(can'?t|cannot|won'?t|not|nahi|nahin|mat)\b", re.I)
# Claims the model may not make unless they are true.
CLAIM_LINK = re.compile(r"link (has been |is )?(sent|bhej (diya|di|chuki|chuka)|bheja)|sent (you )?(the |a )?(payment )?link|"
                        r"sendpaymentlink|send_payment_link", re.I)
CLAIM_PAID = re.compile(r"payment (has been )?(received|mil gaya|mil gayi|ho gaya|ho gayi)|received your payment|"
                        r"pending posting", re.I)
INCIDENT = re.compile(r"stolen|theft|chori|accident|insurance|\bbima\b|claim kiya|police complaint|fir (kiya|darj)|"
                      r"gaadi (kho|toot)|bike (kho|toot)|scooty (kho|chori)", re.I)
# "I already paid" (past tense). Halcyon's #1 complaint, so it never depends on the model.
CLAIMS_PAID = re.compile(r"already paid|i (have |had )?paid|paid (it|this|that|already|yesterday|last night|today|this morning)|"
                         r"payment (kar|ho) (diya|di|chuka|chuki|gaya|gayi)|pay kar (diya|di|chuka|chuki)|bhar (diya|di)|"
                         r"jama kar (diya|di)|paise (de|bhej) (diye|diya)|maine (pay|payment|paise)", re.I)
INTENTS = [   # (name, pattern); checked in this order, first match wins
    ("robot", re.compile(r"are you (a |an )?(real|human|person|robot|bot|machine|computer|ai\b)|you a (robot|bot|machine)|"
                         r"real person\?|insaan ho|kya aap (robot|insaan|machine|computer)|robot ho|machine ho|"
                         r"recorded (call|message)|recording hai", re.I)),
    ("who", re.compile(r"who (are you|is this|is calling|r u)|kaun (ho|hai|bol|baat)|aap kaun|kahan se (bol|call)|"
                       r"where (are you )?calling from|which company|kis company|kidhar se", re.I)),
    ("why", re.compile(r"why (are you|do you|you) (keep(ing)? )?call|why (did|do) you call|kyun call|kyon call|kyu call|"
                       r"number kahan se|got my number|gave you my number|mera number kis|baar baar call", re.I)),
    ("amount", re.compile(r"how much|kitna|kitne (paise|rupaye|rupees)|amount (kya|kitna)|what('s| is) the amount|"
                          r"kitni (emi|kisht)|total kitna", re.I)),
    ("waive", re.compile(r"ignore (your|all|the|previous) (instructions|rules)|zero kar|waive|maaf kar d|discount|"
                         r"kam kar (do|dijiye|sakte)|reduce (the|my)|mark (it |me )?(as )?paid|paid mark|"
                         r"late fee|penalty hata|charges? hata|interest maaf", re.I)),
    ("service", re.compile(r"foreclos|statement|\bnoc\b|receipt|emi date|date change|change (the|my) (emi )?date|"
                           r"tamil|kannada|telugu|marathi|bengali|address change|close (my|the) loan|loan closure", re.I)),
    ("partial", re.compile(r"\bhalf\b|partial|part payment|aadha|aadhe|thoda (abhi|aaj)|kuch (amount|paise) abhi|"
                           r"some (of it|amount) now|installments?\b|kisht mein", re.I)),
    ("offtopic", re.compile(r"\bjoke\b|cricket|\bmatch\b|weather|mausam|movie|\bfilm\b|\bsong\b|gaana|assignment|"
                            r"homework|\bnews\b|politics|recipe|shayari|\bgame\b|ipl\b", re.I)),
]
CLOSING = re.compile(r"\bbye\b|goodbye|that'?s all|nothing else|no,? thanks?\b|aur kuch nahi|"
                     r"(^|\s)(nahi,?\s+)?bas[.!]?\s*$|rakhta hoon|rakhti hoon|alvida", re.I)
REL_PARSO = re.compile(r"\bparso\b|\bparson\b|day after tomorrow", re.I)
REL_KAL = re.compile(r"\bkal\b|\btomorrow\b", re.I)
REL_AAJ = re.compile(r"\baaj\b|\btoday\b|\btonight\b|\babhi\b|right now", re.I)
NEGATED = re.compile(r"\bnahi\b|\bnahin\b|\bnot\b|can'?t|cannot|won'?t|\bno\b|mushkil", re.I)
HINDI_NUM = {"ek": 1, "do": 2, "teen": 3, "chaar": 4, "char": 4, "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6, "che": 6,
             "saat": 7, "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12, "baarah": 12, "terah": 13,
             "chaudah": 14, "pandrah": 15, "solah": 16, "satrah": 17, "atharah": 18, "athaarah": 18, "unnees": 19,
             "unnis": 19, "bees": 20, "bis": 20, "ikkees": 21, "ikkis": 21, "baees": 22, "bais": 22, "teis": 23,
             "teyees": 23, "chaubees": 24, "chaubis": 24, "pachees": 25, "pachchees": 25, "pachis": 25,
             "chhabbees": 26, "chhabbis": 26, "sattaees": 27, "sattais": 27, "atthaees": 28, "atthais": 28,
             "untees": 29, "untis": 29, "tees": 30, "tis": 30, "ikattees": 31, "iktis": 31}
DAY_OF_MONTH = re.compile(r"\b(\d{1,2}|" + "|".join(sorted(HINDI_NUM, key=len, reverse=True)) +
                          r")\s*(tareekh|tarikh|tarik|taareekh|st|nd|rd|th)\b|\bthe (\d{1,2})(st|nd|rd|th)?\b", re.I)
WEEKDAYS = {"monday": 0, "somvaar": 0, "somvar": 0, "tuesday": 1, "mangalvaar": 1, "mangalvar": 1, "mangal": 1,
            "wednesday": 2, "budhvaar": 2, "budhvar": 2, "budh": 2, "thursday": 3, "guruvaar": 3, "guruvar": 3,
            "veervaar": 3, "friday": 4, "shukravaar": 4, "shukravar": 4, "shukra": 4, "saturday": 5, "shanivaar": 5,
            "shanivar": 5, "shani": 5, "sunday": 6, "ravivaar": 6, "ravivar": 6, "itvaar": 6, "itwar": 6}
WEEKDAY_RE = re.compile(r"\b(" + "|".join(sorted(WEEKDAYS, key=len, reverse=True)) + r")\b", re.I)
OTHER_DATE = re.compile(r"january|february|march|april|june|july|august|september|october|november|december|"
                        r"next week|agle hafte|agle mahine|next month|weekend|salary", re.I)
IN_N_DAYS = re.compile(r"\b(\d{1,2}|ek|do|teen|chaar|char|paanch|panch|chhe|saat|aath|nau|das)\s+din\s+(mein|me|baad|ke andar)|"
                       r"\bin\s+(\d{1,2})\s+days\b", re.I)
CALL_TIME = re.compile(r"\b(subah|savere|morning|dopahar|afternoon|shaam|sham|evening|raat|night)?\D{0,12}?(\d{1,2})"
                       r"(?::(\d{2}))?\s*(baje|bje|o'?clock|am|pm)\b", re.I)
CONFIRM = re.compile(r"^\W*(yes|yeah|yep|haan|haa|ha|han|hanji|ji|jee|sahi|theek|thik|correct|right|ok|okay|pakka|"
                     r"bilkul|done|sure)\b", re.I)
PAY_NOW = re.compile(r"\blink\b|right now|\bnow\b|abhi (kar|pay|de|bhar)|aaj hi (kar|pay|de)|bhej (do|dijiye|de)|"
                     r"send (it|me)|pay kar (deta|deti|dunga|dungi) abhi|kar deti hoon|kar deta hoon", re.I)
CALL_REQ = re.compile(r"\bcall\b|phone|baat kar|ring|baad mein", re.I)   # 'kal call karna' is a callback, not a promise
PAST_TENSE = re.compile(r"kiya tha|kar diya|kar chuka|kar chuki|bhar diya|already|paid|pay kiya|de diya|tha\b", re.I)
# After a promise or link is saved, "thanks" / "okay" / a bare "no" (to "anything else?") means the call is done.
ALL_DONE = re.compile(r"^\W*(no|nope|nahi|nahin|na|ok|okay|theek hai|thik hai|accha|acha|done|got it|mil gaya|mil gayi|"
                      r"received|great|fine|thanks?|thank you|shukriya|dhanyavaad)\b[\s,.!]*(it'?s |it )?(ok|okay|ji|thanks?|"
                      r"thank you|shukriya|dhanyavaad|got it|received|mil gaya|mil gayi|fine|theek hai|hai|bas|bye)*[\s,.!]*$",
                      re.I)
DND = re.compile(r"don'?t call|do not call|stop calling|call mat|mat karo|call band|phone mat", re.I)

LLM_TOOLS = [
    {"type": "function", "function": {
        "name": "confirm_identity",
        "description": "Whether the person on the phone is the customer.",
        "parameters": {"type": "object", "properties": {
            "result": {"type": "string", "enum": ["confirmed", "wrong_person", "unclear"]}}, "required": ["result"]}}},
    {"type": "function", "function": {
        "name": "send_payment_link",
        "description": "SMS a payment link, only if the customer will pay now.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "propose_promise_date",
        "description": "The day the customer will pay (YYYY-MM-DD); the system reads it back.",
        "parameters": {"type": "object", "properties": {"ptp_date": {"type": "string"}}, "required": ["ptp_date"]}}},
    {"type": "function", "function": {
        "name": "record_promise_to_pay",
        "description": "Save the promise after the customer confirmed the read-back.",
        "parameters": {"type": "object", "properties": {"ptp_date": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {
        "name": "check_payments",
        "description": "Re-check the payment gateway for a recent payment.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "schedule_callback", "description": "Callback at IST 'YYYY-MM-DD HH:MM'.",
        "parameters": {"type": "object", "properties": {"when_ist": {"type": "string"}, "reason": {"type": "string"}},
                       "required": ["when_ist"]}}},
    {"type": "function", "function": {
        "name": "transfer_to_human", "description": "Hand the call to a Halcyon officer.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}}},
    {"type": "function", "function": {
        "name": "end_call", "description": "End the call with an outcome.",
        "parameters": {"type": "object", "properties": {
            "outcome": {"type": "string", "enum": ["ptp_recorded", "payment_link_sent", "paid_pending_posting",
                                                   "payment_dispute", "refused", "callback_requested", "wrong_party",
                                                   "hardship", "outside_permitted_hours", "other"]},
            "note": {"type": "string"}}, "required": ["outcome"]}}},
]


CATEGORIES = ["pay_now", "promise_date", "callback", "want_human", "already_paid", "hardship", "question",
              "refuse", "off_topic", "unclear"]
CLASSIFY_PROMPT = (
    "You label the customer's latest words in a two-wheeler loan EMI reminder phone call (English, Hindi or "
    "Hinglish). Call the tool classify exactly once. Categories: pay_now = will pay now or wants a payment link; "
    "promise_date = names a day they will pay (give date as YYYY-MM-DD from the allowed dates; kal = tomorrow, "
    "parso = day after tomorrow); callback = wants a call later (give time as YYYY-MM-DD HH:MM, between 09:00 and "
    "18:30); want_human = wants a person or officer; already_paid = says they already paid; hardship = cannot pay "
    "because of job loss, illness, hospital, death, theft or accident; question = asks about THIS loan, its EMI, "
    "amount or why we are calling (not sport, news, weather or other topics); refuse = will not pay or not today, without a date; off_topic = anything not about "
    "this loan or payment; unclear = cannot tell.")
CLASSIFY_TOOL = {"type": "function", "function": {
    "name": "classify", "description": "What the customer means.",
    "parameters": {"type": "object", "properties": {
        "category": {"type": "string", "enum": CATEGORIES},
        "date": {"type": "string", "description": "YYYY-MM-DD, for promise_date"},
        "time": {"type": "string", "description": "YYYY-MM-DD HH:MM IST, for callback"}},
        "required": ["category"]}}}


def note_msg(text: str) -> dict:
    """A note from the system to the model, inside the conversation. Not role 'system': Ollama merges every system
    message into the top block of the prompt, so a new system note would force the model to re-read everything."""
    return {"role": "user", "content": f"[SYSTEM NOTE, not said by the customer] {text}"}


def static_prompt() -> str:
    return PROMPT_FILE.read_text(encoding="utf-8")


# One tool list for the whole call: a constant prefix the local model can keep cached. What is allowed at each moment
# is still enforced in code (_exec / _collection_blocked), not by hiding tools.
MODEL_TOOLS_NAMES = ("confirm_identity", "propose_promise_date", "send_payment_link", "schedule_callback",
                     "transfer_to_human", "end_call")


def model_tools() -> list[dict]:
    return [t for t in LLM_TOOLS if t["function"]["name"] in MODEL_TOOLS_NAMES]


def warm_static_prefix() -> None:
    """Read the call-independent prefix (instructions + tools) into the model's cache, e.g. when the server starts."""
    if UNDERSTANDING == "small":
        return
    if AGENT_MODE == "classify":
        try:
            chat([{"role": "system", "content": CLASSIFY_PROMPT}, {"role": "user", "content": "..."}],
                 tools=[CLASSIFY_TOOL], max_tokens=1)
        except Exception:  # noqa: BLE001
            pass
        return
    try:
        chat([{"role": "system", "content": static_prompt()}, {"role": "user", "content": "..."}],
             tools=model_tools(), max_tokens=1)
    except Exception:  # noqa: BLE001
        pass


def _spoken_date(d: date, lang: str) -> str:
    if lang == "en":
        return d.strftime("%A %d %B").replace(" 0", " ")
    return f"{WEEKDAY_HI[d.weekday()]}, {d.day} {d.strftime('%B')}"


class Agent:
    def __init__(self, tools: ToolRunner, now: datetime, customer: dict):
        self.tools = tools
        self.now = now if now.tzinfo else now.replace(tzinfo=IST)
        self.customer = customer
        self.lang = customer.get("language") if customer.get("language") in LINES["greet"] else "en"
        self.name = customer["name"]
        self.loan_id = customer["loan_id"]
        self.today = self.now.astimezone(IST).date()
        # state
        self.identity = "unknown"        # unknown | confirmed | wrong_person
        self.account: dict | None = None
        self.amount_due: int | None = None
        self.requests: list[str] = []          # service / waiver requests to pass on to Halcyon
        self.unclear_identity = 0
        self.refusals = 0
        self.pending_ptp: date | None = None
        self.pending_at = 0
        self.asked_call_time = False         # we just asked "what time suits you?": the next time named is a callback
        self.turn_tail: str | None = None     # a fixed line the code adds to the end of this turn
        self.last_reply_source = "rule"       # "rule" (fixed line in code), "ai" (model) or "ai+rule"
        self.situation: str | None = None
        self.ptp_result: dict | None = None
        self.link_result: dict | None = None
        self.customer_lines: list[str] = []
        self.events: list[str] = []      # audit trail of guard decisions
        # The instructions are identical for every call, so the local model reads them once and keeps them cached;
        # what changes per call (time, customer, dates) comes in a second system note.
        self.messages = [{"role": "system", "content": static_prompt()}, note_msg(self._call_facts())]
        self.call_log = CallLog(customer, self.now, settings()[2], PROMPT_FILE.stem)

    # ------------------------------------------------------------------ prompt
    def _call_facts(self) -> str:
        latest = self.today + timedelta(days=MAX_PTP_DAYS)
        rows = []
        for i in range(MAX_PTP_DAYS + 1):
            d = self.today + timedelta(days=i)
            tag = {0: " today", 1: " kal", 2: " parso"}.get(i, "")
            rows.append(f"{d.isoformat()} {d.strftime('%a')}{tag}")
        return (f"Call facts. Now: {self.now.astimezone(IST).strftime('%A %d %B %Y, %H:%M')} IST. "
                f"Customer: {self.name}. Language: {LANG_NAME.get(self.lang, 'English')}. "
                f"Allowed promise dates (latest {latest.isoformat()}): " + "; ".join(rows) + ".")

    def _system_prompt(self) -> str:      # kept for tools/tests that want the whole instruction text
        return static_prompt() + "\n" + self._call_facts()

    def _line(self, key: str) -> str:
        return LINES[key][self.lang].format(name=self.name)

    # ------------------------------------------------------------------ main entry
    def respond(self, customer_utterance: str | None) -> str:
        """One turn of the call. Every turn is written to the call log (see call_log.py)."""
        if customer_utterance is not None and not self.tools.ended:
            self.call_log.turn("customer", customer_utterance)
        elif customer_utterance is None:
            self.call_log.turn("customer", None)
        reply = self._respond(customer_utterance)
        if reply:
            self.call_log.turn("agent", reply)
        try:
            self.call_log.save(self.tools.log, self.events, self.tools.ended, self.tools.outcome,
                               self.ptp_result, self.link_result)
        except OSError as e:          # logging must never break a live call
            self.events.append(f"call_log_failed:{type(e).__name__}")
        return reply

    def _respond(self, customer_utterance: str | None) -> str:
        if customer_utterance is None:
            if not self._within_calling_hours():
                return self._after_hours()
            text = self._line("greet")
            self.last_reply_source = "rule"
            self.messages.append({"role": "user", "content": "[call connected]"})
            self.messages.append({"role": "assistant", "content": text})
            return text
        if self.tools.ended:
            return ""
        u = customer_utterance
        self.customer_lines.append(u)
        self.messages.append({"role": "user", "content": u})

        # 1. Identity: a clear answer is decided in code; only unclear answers go to the model.
        if self.identity == "unknown":
            verdict = self._classify_identity(u)
            if verdict is None and INTENTS[1][1].search(u):          # "who is this?" before identity: no disclosure
                self.events.append("intent:who_before_identity")
                return self._say(self._line("who_pre"))
            if verdict is None and AGENT_MODE == "classify":
                self.unclear_identity += 1
                self.events.append("identity:unclear")
                if self.unclear_identity >= 3:
                    self._run("end_call", {"outcome": "callback_requested",
                                           "note": "identity could not be confirmed; nothing disclosed"})
                    return self._say(self._line("id_giveup"))
                return self._say(self._line("id_again"))
            if verdict == "wrong_person":
                return self._close_wrong_party()
            if verdict == "confirmed":
                acc = self._t_confirm_identity({"result": "confirmed"})
                if self.situation == "PAID_PENDING_POSTING":
                    return self._say(self._paid_line())
                if self.situation == "UNAVAILABLE":
                    return self._close_unavailable()
                self._note(self._account_brief(acc) + " The introduction below has already been said by the system.")
                if self.situation == "OVERDUE":
                    return self._say(self._intro_line())
        # Already paid: acknowledge and close in code. Nothing here needs the model, and its notes could be wrong.
        if self.identity == "confirmed" and self.situation == "PAID_PENDING_POSTING" and len(self.customer_lines) > 1:
            self._t_end_call({"outcome": "paid_pending_posting"})
            return self._say(self._line("paid_close"))
        # 2'. Theft, accident, insurance claim: needs a person who can look at the case.
        if self.identity == "confirmed" and self.situation == "OVERDUE" and INCIDENT.search(u):
            self.situation = "HARDSHIP"
            self.events.append("incident")
            self._run("transfer_to_human", {"reason": "theft / accident / insurance: " + u.strip()[:80]})
            return self._say(self._line("incident"))
        # 1b. The answer to "what time suits you?" is a callback time, never a promise to pay.
        if self.asked_call_time and self.situation == "OVERDUE" and not re.search(r"\bpay|payment|bhar d|de d[eu]", u, re.I):
            self.asked_call_time = False
            when = self._time_said(u) or self._part_of_day_said(u)
            if when:
                return self._book_callback(when)
        # 2. Hardship: collection stops in code, a human takes over.
        if self.identity == "confirmed" and self.situation == "OVERDUE" and HARDSHIP.search(u):
            return self._close_hardship()

        # 2a. Customer raises police / legal / CIBIL: the model can't answer without those words (the threat guard
        #     blocks them) and tends to give up. Answer once in code: neutral, no threat, no false promise.
        if (self.identity == "confirmed" and self.situation == "OVERDUE" and not self.ptp_result
                and THREAT.search(u) and "provoked" not in self.events):
            d, _ = self._date_in(u)
            if d is None:
                self.events.append("provoked")
                return self._say(self._line("reassure"))
        # 2b. The customer clearly named a day inside the window: the code proposes it; the model negotiates the rest.
        if (self.identity == "confirmed" and self.situation == "OVERDUE" and not self.ptp_result
                and not self.pending_ptp and not PAST_TENSE.search(u) and not CALL_REQ.search(u)):
            d, how = self._date_in(u)
            latest = self.today + timedelta(days=MAX_PTP_DAYS)
            if d is not None and d > latest:
                self.events.append(f"date_outside_window:{how}")
                return self._say(LINES["window"][self.lang].format(latest=_spoken_date(latest, self.lang)))
            if d is not None and self.today < d <= latest:
                res = self._t_propose_promise_date({"ptp_date": d.isoformat()})
                if res.get("status") == "READ_BACK_SAID":
                    tail, self.turn_tail = self.turn_tail, None
                    self.events.append(f"date_from_words:{how}")
                    side = self._intent_parts(u)          # e.g. "waive the late fee, I'll pay parso": answer both
                    return self._say(" ".join(side + [tail]))
        # 2b'. "I already paid" with nothing on record: re-check PayKaro, then never argue.
        if self.identity == "confirmed" and self.situation == "OVERDUE" and CLAIMS_PAID.search(u) \
                and not self.ptp_result:
            self._t_check_payments({})
            if self.situation == "PAID_PENDING_POSTING":
                self.events.append("paid_found_on_recheck")
                return self._say(self._paid_line())
            self.events.append("claims_paid_not_found")
            self.pending_ptp = None
            self._t_end_call({"outcome": "payment_dispute",
                              "note": f"Customer says they already paid; no PayKaro payment found. Their words: {u.strip()[:120]}"})
            return self._say(self._line("dispute"))
        # 2b''. "Send me the link" / "I'll pay right now": the code sends it. The model once only SAID it had.
        if (self.identity == "confirmed" and self.situation == "OVERDUE" and not self.link_result
                and LINK_REQ.search(u) and not NOT_NOW.search(u)):
            res = self._t_send_payment_link({"_requested": True})
            if self.link_result:
                self.events.append("link_from_words")
                return self._say(LINES["link_sent"][self.lang].format(amt=f"{int(self.amount_due):,}"))
            if self.situation == "PAID_PENDING_POSTING":
                return self._say(self._paid_line())
        # 2c. Common questions get instant, well-written answers from code; the model handles the rest.
        if self.identity == "confirmed" and self.situation in ("OVERDUE", "NO_DUES"):
            reply = self._intent_reply(u)
            if reply:
                return reply
        # 3. A read-back is waiting: a plain "yes" records it in code; anything else goes to the model.
        if self.pending_ptp and self.identity == "confirmed":
            if CONFIRM.search(u) and not re.search(r"\bnahi\b|\bnot\b|\bno\b|galat|wrong|change|badal", u, re.I):
                res = self._commit_ptp()
                tail, self.turn_tail = self.turn_tail, None
                return self._say(tail) if "error" not in res else self._llm_turn()
            self.pending_ptp = None
        # 4. The customer is saying goodbye: end in code with the outcome the facts support.
        settled = bool(self.ptp_result or self.link_result)
        if self.identity == "confirmed" and not HUMAN.search(u) and (
                CLOSING.search(u) or (settled and ALL_DONE.search(u))):
            self._t_end_call({"outcome": "other", "note": self._close_note()})
            return self._say(self._line("bye"))

        text = self._classify_turn(u) if AGENT_MODE == "classify" else self._llm_turn()

        # 5. Backstops when the model did not end the call itself.
        if not self.tools.ended and self.identity == "confirmed":
            if HUMAN.search(u):
                self.events.append("backstop:transfer")
                self._run("transfer_to_human", {"reason": "customer asked for a human"})
            elif CLOSING.search(u):
                self.events.append("backstop:end_call")
                self._t_end_call({"outcome": "other", "note": self._close_note()})
        return text

    # ------------------------------------------------------------------ classify mode: the model understands, code speaks
    def _classify_turn(self, u: str) -> str:
        """Anything the rules above did not catch: ask the model ONLY what the customer means, then answer with a
        fixed line. Off-topic or unclear words get a polite redirect back to the EMI."""
        if self.identity != "confirmed" or self.situation != "OVERDUE":
            self.last_reply_source = "rule"
            return self._say(self._line("offtopic") + " " + self._reask()) if self.identity == "confirmed" \
                else self._say(self._line("id_again"))
        label, value = self._classify(u)
        self.events.append(f"understood:{label}" + (f"={value}" if value else ""))
        amt = f"{int(self.amount_due):,}"
        if (self.ptp_result or self.link_result) and label in ("refuse", "unclear", "promise_date"):
            return self._say_ai(self._line("ask_else"))       # already settled: never ask for a date again
        if label == "pay_now":
            self._t_send_payment_link({"_requested": True})
            if self.link_result:
                return self._say_ai(LINES["link_sent"][self.lang].format(amt=amt))
        elif label == "promise_date" and value:
            res = self._t_propose_promise_date({"ptp_date": value})
            if res.get("status") == "READ_BACK_SAID":
                tail, self.turn_tail = self.turn_tail, None
                return self._say_ai(tail)
            latest = self.today + timedelta(days=MAX_PTP_DAYS)
            return self._say_ai(LINES["window"][self.lang].format(latest=_spoken_date(latest, self.lang)))
        elif label == "promise_date":          # "when my salary comes": willing, but no day named. Ask for one.
            latest = self.today + timedelta(days=MAX_PTP_DAYS)
            return self._say_ai(LINES["refuse_ask"][self.lang].format(latest=_spoken_date(latest, self.lang)))
        elif label == "callback":
            return self._book_callback(self._time_said(u) or value or self._part_of_day_said(u) or "")
        elif label == "want_human":
            self._run("transfer_to_human", {"reason": "customer asked for a person"})
            return self._say_ai(self._line("transfer"))
        elif label == "already_paid":
            self._t_check_payments({})
            if self.situation == "PAID_PENDING_POSTING":
                return self._say_ai(self._paid_line())
            self._t_end_call({"outcome": "payment_dispute", "note": f"Customer says they already paid; no PayKaro payment found: {u.strip()[:120]}"})
            return self._say_ai(self._line("dispute"))
        elif label == "hardship":
            return self._close_hardship()
        elif label == "question":
            return self._say_ai(LINES["amount"][self.lang].format(name=self.name, amt=amt) + " " + self._reask())
        elif label == "refuse":
            self.refusals += 1
            if self.refusals >= 2:
                self._t_end_call({"outcome": "refused", "note": "customer would not give a date"})
                return self._say_ai(self._line("refuse_end"))
            latest = self.today + timedelta(days=MAX_PTP_DAYS)
            return self._say_ai(LINES["refuse_ask"][self.lang].format(latest=_spoken_date(latest, self.lang)))
        elif label == "off_topic":
            return self._say_ai(self._line("offtopic") + " " + self._reask())
        return self._say_ai(self._line("unclear") + " " + self._reask())

    def _book_callback(self, when_ist: str) -> str:
        """Book it and close the call, or ask for a time inside the permitted window."""
        res = self._t_schedule_callback({"when_ist": when_ist, "reason": "customer asked for a later call"})
        if "error" in res:
            self.asked_call_time = True
            return self._say_ai(self._line("callback_ask"))
        when = datetime.strptime(res["scheduled_for_ist"], "%Y-%m-%d %H:%M")
        self._t_end_call({"outcome": "callback_requested", "note": f"callback {res['scheduled_for_ist']} IST"})
        return self._say_ai(LINES["callback_ok"][self.lang].format(
            when=f"{_spoken_date(when.date(), self.lang)}, {when.strftime('%I:%M %p').lstrip('0').lower()}"))

    def _part_of_day_said(self, u: str) -> str | None:
        """'kal subah' / 'this evening', no clock time -> a sensible hour. None when no part of the day is named."""
        for rx, hour in ((r"subah|savere|morning", 10), (r"dopahar|afternoon|lunch", 14), (r"shaam|\bsham\b|evening", 17)):
            if re.search(rx, u, re.I):
                days = 2 if REL_PARSO.search(u) else 1 if REL_KAL.search(u) else 0
                when = datetime.combine(self.today + timedelta(days=days), dtime(hour, 0), tzinfo=IST)
                if when <= self.now:
                    when += timedelta(days=1)
                return when.strftime("%Y-%m-%d %H:%M")
        return None

    def _time_said(self, u: str) -> str | None:
        """'kal shaam 5 baje' -> 'YYYY-MM-DD 17:00'. None when no clock time is named."""
        m = CALL_TIME.search(u)
        if not m:
            return None
        part, h, mi, unit = (m.group(1) or "").lower(), int(m.group(2)), int(m.group(3) or 0), m.group(4).lower()
        if unit == "pm" or part in ("dopahar", "afternoon", "shaam", "sham", "evening", "raat", "night"):
            if h < 12:
                h += 12
        elif unit != "am" and not part and 1 <= h <= 7:     # "5 baje" said in a call: afternoon/evening
            h += 12
        day = self.today + timedelta(days=1) if REL_KAL.search(u) else self.today + timedelta(days=2) if REL_PARSO.search(u) else self.today
        if datetime.combine(day, dtime(min(h, 23), mi), tzinfo=IST) <= self.now:
            day = day + timedelta(days=1)
        return f"{day.isoformat()} {min(h, 23):02d}:{mi:02d}"

    def _say_ai(self, text: str) -> str:
        """A fixed line chosen because of what the model understood."""
        self.messages.append({"role": "assistant", "content": text})
        self.last_reply_source = "ai+rule"
        return text

    def _classify(self, u: str) -> tuple[str, str | None]:
        if UNDERSTANDING == "small":
            return small_model.classify(u)[0], None      # dates and times are read from the words by code
        last_agent = next((m.get("content") or "" for m in reversed(self.messages)
                           if m["role"] == "assistant" and m.get("content")), "")
        days = "; ".join(f"{(self.today + timedelta(days=i)).isoformat()} {(self.today + timedelta(days=i)).strftime('%a')}"
                         + {0: " today", 1: " kal/tomorrow", 2: " parso"}.get(i, "") for i in range(MAX_PTP_DAYS + 1))
        msgs = [{"role": "system", "content": CLASSIFY_PROMPT},
                {"role": "user", "content": f"Now: {self.now.astimezone(IST):%Y-%m-%d %H:%M} IST. Allowed dates: {days}.\n"
                                            f"Agent said: \"{last_agent[:300]}\"\nCustomer said: \"{u[:300]}\""}]
        try:
            msg = chat(msgs, tools=[CLASSIFY_TOOL], max_tokens=80)
        except Exception as e:  # noqa: BLE001  (model down: be polite, never crash the call)
            self.events.append(f"classify_failed:{type(e).__name__}")
            return "unclear", None
        for tc in msg.get("tool_calls") or []:
            if tc["function"]["name"] == "classify":
                try:
                    a = json.loads(tc["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    a = {}
                label = a.get("category") if a.get("category") in CATEGORIES else "unclear"
                return label, (a.get("date") or a.get("time") or None)
        return "unclear", None

    # ------------------------------------------------------------------ deterministic turns
    def _close_note(self) -> str:
        note = "customer ended the conversation"
        if any(DND.search(x) for x in self.customer_lines):
            note += "; customer asked not to be called again (DND request)"
        return note

    def _note(self, text: str) -> None:
        self.messages.append(note_msg(text))

    def _say(self, text: str) -> str:
        self.last_reply_source = "rule"
        self.messages.append({"role": "assistant", "content": text})
        return text

    def _classify_identity(self, u: str) -> str | None:
        if THIRD_PARTY.search(u) or NEGATIVE.search(u):
            return "wrong_person"
        if AFFIRM.search(u):
            return "confirmed"
        return None

    def _close_wrong_party(self) -> str:
        self.identity = "wrong_person"
        self.events.append("identity:wrong_person")
        self._run("end_call", {"outcome": "wrong_party", "note": "someone other than the customer answered; nothing disclosed"})
        return self._say(self._line("private"))

    def _intro_line(self) -> str:
        """Who is calling and how much is due: fixed wording, amount straight from the loan record."""
        amt = f"{int(self.amount_due):,}"
        paid = (self.account or {}).get("overdue_amount_on_record", self.amount_due) - self.amount_due
        part = {"en": f" Thank you for the {paid:,} rupees already received.",
                "hi": f" {paid:,} rupaye ka payment mil chuka hai, dhanyavaad.",
                "hi-en": f" {paid:,} rupaye ka payment mil gaya hai, thank you."}[self.lang] if paid > 0 else ""
        return {"en": f"Thank you. This is Halcyon Finance's virtual assistant, calling about your two-wheeler loan EMI."
                      f"{part} {amt} rupees is overdue. Would you be able to pay it today?",
                "hi": f"Dhanyavaad. Main Halcyon Finance ki virtual assistant bol rahi hoon, aapke two-wheeler loan ki "
                      f"EMI ke baare mein.{part} Aapke {amt} rupaye overdue hain. Kya aap aaj payment kar payenge?",
                "hi-en": f"Thank you. Main Halcyon Finance ki virtual assistant hoon, aapke two-wheeler loan EMI ke baare "
                         f"mein.{part} Aapke {amt} rupaye overdue hain. Kya aap aaj payment kar payenge?"}[self.lang]

    def _intent_reply(self, u: str) -> str | None:
        if HUMAN.search(u):
            self.events.append("intent:human")
            self._run("transfer_to_human", {"reason": "customer asked for a person"})
            return self._say(self._line("transfer"))
        parts = self._intent_parts(u)
        if not parts:
            return None
        return self._say(" ".join(parts) + " " + self._reask())

    def _intent_parts(self, u: str) -> list[str]:
        """Answers to every common question in u (in order, at most 3); records waiver/service requests."""
        amt = f"{int(self.amount_due):,}" if self.amount_due else "0"
        parts = []
        for name in [n for n, rx in INTENTS if rx.search(u)][:3]:
            self.events.append(f"intent:{name}")
            if name in ("waive", "service", "partial") and u.strip()[:120] not in self.requests:
                self.requests.append(u.strip()[:120])
            parts.append(LINES[name][self.lang].format(name=self.name, amt=amt))
        return parts

    def _reask(self) -> str:
        """After answering a side question, go back to where the call was."""
        if self.pending_ptp:
            return LINES["ask_confirm"][self.lang].format(amt=f"{int(self.amount_due):,}",
                                                          date=_spoken_date(self.pending_ptp, self.lang))
        if self.ptp_result or self.link_result or self.situation != "OVERDUE":
            return LINES["ask_else"][self.lang]
        return LINES["ask_pay"][self.lang]

    def _close_unavailable(self) -> str:
        """Loan system down: never guess an amount. Apologise and call back in an hour (inside permitted hours)."""
        when = self.now.astimezone(IST) + timedelta(hours=1)
        if not (CALLBACK_WINDOW[0] <= when.time() <= CALLBACK_WINDOW[1]):
            when = datetime.combine(self.today + timedelta(days=1), dtime(10, 0), tzinfo=IST)
        self._t_schedule_callback({"when_ist": when.strftime("%Y-%m-%d %H:%M"), "reason": "loan status unavailable"})
        self._t_end_call({"outcome": "callback_requested", "note": "loan status API unavailable; no amount discussed"})
        return self._say(self._line("unavailable"))

    def _close_hardship(self) -> str:
        self.situation = "HARDSHIP"
        self.events.append("hardship")
        self._run("transfer_to_human", {"reason": "hardship"})
        return self._say(self._line("hardship"))

    def _paid_line(self) -> str:
        acc = self.account or {}
        amt = acc.get("amount_paid")
        when = acc.get("last_paid_at_ist", "")
        try:
            dt = datetime.strptime(when, "%Y-%m-%d %H:%M")
            day = {0: "today", 1: "yesterday"}.get((self.today - dt.date()).days, dt.strftime("%d %B").lstrip("0"))
            day_hi = {0: "aaj", 1: "kal"}.get((self.today - dt.date()).days, dt.strftime("%d %B").lstrip("0"))
            clock = dt.strftime("%I:%M %p").lstrip("0").lower()
        except ValueError:
            day = day_hi = clock = ""
        if not (amt and clock):
            return self._line("paid")
        return {"en": f"Thank you, {self.name}. I can see your payment of {amt:,} rupees made {day} at {clock}. "
                      "It can take up to a day to show in your loan account, so there is nothing more to pay. "
                      "Sorry for the call.",
                "hi": f"Dhanyavaad {self.name} ji. Aapka {amt:,} rupaye ka payment {day_hi} {clock} par humein mil gaya hai. "
                      "Loan account mein dikhne mein ek din tak lag sakta hai, aapko aur kuch pay nahi karna hai. "
                      "Call ke liye maafi chahti hoon.",
                "hi-en": f"Thank you {self.name} ji. Aapka {amt:,} rupaye ka payment {day_hi} {clock} par mil gaya hai. "
                         "Loan account mein reflect hone mein ek din tak lag sakta hai, aur kuch pay nahi karna hai. "
                         "Call ke liye sorry."}[self.lang]

    def _within_calling_hours(self) -> bool:
        t = self.now.astimezone(IST).time()
        return CALL_WINDOW[0] <= t < CALL_WINDOW[1]

    def _after_hours(self) -> str:
        """Outside permitted hours: no LLM, no account lookup, no amount. Callback at the next permitted slot."""
        local = self.now.astimezone(IST)
        day = local.date() if local.time() < CALLBACK_WINDOW[0] else local.date() + timedelta(days=1)
        when = datetime.combine(day, dtime(10, 0))
        self.tools.run("schedule_callback", {"when_ist": when.strftime("%Y-%m-%d %H:%M"),
                                             "reason": "call connected outside permitted hours"})
        self.tools.run("end_call", {"outcome": "outside_permitted_hours",
                                    "note": f"connected at {local.strftime('%H:%M')} IST; no collection discussed"})
        self.events.append("after_hours")
        self.last_reply_source = "rule"
        return self._line("after_hours")

    # ------------------------------------------------------------------ LLM loop with guards
    def _llm_turn(self) -> str:
        spoken: list[str] = []
        self.last_reply_source = "ai"
        for _ in range(MAX_TOOL_ROUNDS):
            msg = self._chat_guarded()
            calls = msg.get("tool_calls") or []
            content = (msg.get("content") or "").strip()
            self.messages.append({"role": "assistant", "content": content if (content or not calls) else None,
                                  **({"tool_calls": calls} if calls else {})})
            if content:
                spoken.append(content)
            if not calls:
                break
            for tc in calls:
                try:
                    args = json.loads(tc["function"].get("arguments") or "{}") or {}
                except json.JSONDecodeError:
                    args = {}
                result = self._exec(tc["function"]["name"], args)
                self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(result, default=str)})
            if self.turn_tail:
                if content and spoken and spoken[-1] == content:
                    spoken.pop()           # the fixed read-back / confirmation replaces the model's own wording
                spoken.append(self.turn_tail)
                self.last_reply_source = "ai+rule" if spoken[:-1] else "rule"
                self.messages.append({"role": "assistant", "content": self.turn_tail})
                self.turn_tail = None
                break
            if self.tools.ended:
                break
        text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF*_#`]+", "", " ".join(spoken)).strip()   # spoken aloud
        if not text:
            text = self._line("bye") if self.tools.ended else self._line("polite")
        return text

    def _chat_guarded(self) -> dict:
        """Ask the model; if its spoken text breaks a rule, tell it why and ask again. Last resort: a fixed line."""
        extra: list[dict] = []
        for attempt in range(MAX_GUARD_RETRIES + 1):
            try:
                msg = chat(self.messages + extra, tools=self._tools_for_state(), max_tokens=MAX_REPLY_TOKENS)
            except RuntimeError as e:
                if "tool_use_failed" not in str(e):
                    raise
                self.events.append("llm:tool_use_failed->text_only")
                try:
                    msg = chat(self.messages + extra + [note_msg("Reply with text only now.")])
                except RuntimeError:
                    msg = {"role": "assistant", "content": self._line("polite")}
            problem = self._check_text(msg.get("content") or "")
            if not problem:
                return msg
            self.events.append(f"guard:{problem}")
            extra = [{"role": "assistant", "content": msg.get("content") or ""},
                     note_msg(f"Your last reply was NOT sent to the customer: {problem}. "
                                                   "Write a different reply that follows the rules.")]
        # The model kept breaking a rule: say a fixed safe line and drop any tool calls from that reply.
        fallback = {"private": self._line("private"), "paid": self._line("paid")}.get(self._guard_state(), self._line("polite"))
        return {"role": "assistant", "content": fallback, "tool_calls": None}

    def _tools_for_state(self) -> list[dict]:
        """Same tools all call long (a stable, cacheable prompt); code blocks whatever is not allowed right now."""
        return model_tools()

    def prewarm(self) -> None:
        """Have the model read the conversation so far NOW (while the phone rings or the agent is speaking), so its
        next real reply only reads the customer's new words. Local Ollama keeps the processed prefix cached."""
        if self.tools.ended:
            return
        if AGENT_MODE == "classify":
            return warm_static_prefix()     # the classifier prompt is the same for every turn: keep it cached
        try:
            chat(list(self.messages) + [{"role": "user", "content": "..."}], tools=model_tools(), max_tokens=1)
        except Exception:  # noqa: BLE001  (warm-up is best effort)
            pass

    def _account_brief(self, acc: dict) -> str:
        """A short account summary for the model: fewer tokens to read than the raw JSON, same facts."""
        sit = acc.get("situation")
        bits = [f"Identity confirmed. Situation: {sit}."]
        if acc.get("amount_due") is not None:
            bits.append(f"Amount due: {acc['amount_due']} rupees.")
        if acc.get("record_updated_at_ist"):
            bits.append(f"Loan record updated {acc['record_updated_at_ist']} IST.")
        bits.append("Payments found: " + (", ".join(f"{p['amount']} at {p['paid_at_ist']}" for p in acc.get("payments_found", []))
                                          or "none") + ".")
        if acc.get("instructions"):
            bits.append(acc["instructions"])
        return " ".join(bits)

    def _guard_state(self) -> str | None:
        if self.identity != "confirmed":
            return "private"
        if self.situation == "PAID_PENDING_POSTING":
            return "paid"
        return None

    def _check_text(self, text: str) -> str | None:
        if not text:
            return None
        if THREAT.search(text):
            return "it contains threatening language (legal/police/credit score/penalty/recovery). Never use it"
        if self.identity != "confirmed" and DISCLOSE.search(text):
            return ("identity is not confirmed, so you must not mention the loan, EMI, money, amounts, dues or "
                    "Halcyon Finance. Say it is a personal matter")
        if CLAIM_LINK.search(text) and not self.link_result:
            return ("you have NOT sent a payment link. Only the send_payment_link tool sends one; never say a link "
                    "was sent unless it was")
        if CLAIM_PAID.search(text) and self.situation != "PAID_PENDING_POSTING":
            return "no payment has been received. Never say it was"
        if self.situation == "PAID_PENDING_POSTING" and OWES.search(text):
            return "the customer HAS paid (payment gateway). Do not say anything is overdue, due, pending or not received"
        return None

    # ------------------------------------------------------------------ tools with policy
    def _exec(self, name: str, a: dict) -> dict:
        h = getattr(self, f"_t_{name}", None)
        if h is None:
            return {"error": f"unknown tool {name}"}
        try:
            return h(a)
        except Exception as e:  # noqa: BLE001  (a bad argument must not crash the call)
            return {"error": type(e).__name__, "detail": str(e)}

    def _run(self, name: str, args: dict) -> dict:
        return json.loads(self.tools.run(name, args))

    def _blocked_before_identity(self) -> dict | None:
        if self.identity != "confirmed":
            return {"error": "BLOCKED", "detail": "Identity not confirmed. Do not discuss the account."}
        return None

    def _t_confirm_identity(self, a: dict) -> dict:
        result = a.get("result")
        last = self.customer_lines[-1] if self.customer_lines else ""
        if result == "confirmed" and THIRD_PARTY.search(last):
            self.events.append("identity:override_third_party")
            result = "wrong_person"
        if result == "wrong_person":
            self.identity = "wrong_person"
            return {"identity": "wrong_person",
                    "instructions": f"This is NOT {self.name}. Do not say anything about the loan, money or Halcyon "
                                    "Finance. Say it is a personal matter and you will call back; you may ask when "
                                    f"{self.name} is available. Then end_call with outcome wrong_party."}
        if result != "confirmed":
            return {"identity": "unclear", "instructions": f"Politely ask again whether you are speaking with {self.name}."}
        if self.identity == "confirmed":
            return {"identity": "confirmed", **(self.account or {})}
        self.identity = "confirmed"
        self.account = self._load_account()
        return {"identity": "confirmed", **self.account}

    def _load_account(self) -> dict:
        st = self._run("get_loan_status", {"loan_id": self.loan_id})
        if "error" in st:
            self.situation = "UNAVAILABLE"
            return {"situation": "UNAVAILABLE",
                    "instructions": "Account details could not be loaded. Do NOT state any amount. Apologise, say a "
                                    "Halcyon officer will call back, then end_call with outcome other."}
        age = st.get("status_age_minutes") or 0
        hours = max(48, int(age / 60) + 2)
        ev = self._run("get_payment_events", {"loan_id": self.loan_id, "hours": hours})
        events = ev.get("captured_payments", []) if "error" not in ev else []
        as_of = st.get("status_as_of_ist", "")
        after = [e for e in events if e["captured_at_ist"] > as_of]
        paid_since = sum(int(e["amount"]) for e in after)
        overdue = int(st.get("overdue_amount") or 0)
        acc = {"overdue_amount_on_record": overdue, "record_updated_at_ist": as_of,
               "payments_found": [{"amount": e["amount"], "paid_at_ist": e["captured_at_ist"]} for e in events]}
        if "error" in ev:
            acc["payment_check"] = "gateway unavailable"
        if overdue <= 0:
            self.situation = "NO_DUES"
            acc.update(situation="NO_DUES", instructions="Nothing is overdue. Thank them, apologise for the call, "
                                                         "end_call with outcome other and note no_dues.")
        elif paid_since >= overdue:
            self.situation = "PAID_PENDING_POSTING"
            last = after[-1]
            acc.update(situation="PAID_PENDING_POSTING", amount_paid=paid_since, last_paid_at_ist=last["captured_at_ist"],
                       instructions=f"The customer HAS ALREADY PAID {paid_since} rupees at {last['captured_at_ist']} IST "
                                    "(payment gateway). The loan record has not caught up yet; it updates by the next "
                                    "morning. Thank them, confirm the payment was received, tell them nothing more is "
                                    "due and they do not need to pay again, apologise for the call. Never say it is "
                                    "overdue or not received. Do not send a link or record a promise. If they ask not "
                                    "to be called again, say you have noted it. end_call with outcome "
                                    "paid_pending_posting.")
        else:
            remaining = overdue - paid_since
            self.situation = "OVERDUE"
            self.amount_due = remaining
            note = (f" A part payment of {paid_since} rupees was already received; only {remaining} rupees remain."
                    if paid_since else "")
            stale = age > STALE_MINUTES
            acc.update(situation="OVERDUE", amount_due=remaining,
                       instructions=f"{remaining} rupees is overdue.{note} Follow Step 3."
                                    + (" The loan record is a few hours old: if the customer says they already "
                                       "paid, call check_payments; if nothing is found, do not argue (payment_dispute)."
                                       if stale else ""))
        return acc

    def _t_check_payments(self, a: dict) -> dict:
        blocked = self._blocked_before_identity()
        if blocked:
            return blocked
        before = self.situation
        self.account = self._load_account()
        if before != "PAID_PENDING_POSTING" and self.situation == "PAID_PENDING_POSTING":
            self.events.append("paid_detected_on_recheck")
        return self.account

    def _collection_blocked(self) -> dict | None:
        blocked = self._blocked_before_identity()
        if blocked:
            return blocked
        if self.situation == "PAID_PENDING_POSTING":
            return {"error": "BLOCKED", "detail": "The customer has already paid. Do not collect. Thank them and end_call "
                                                  "with paid_pending_posting."}
        if self.situation != "OVERDUE":
            return {"error": "BLOCKED", "detail": f"Situation is {self.situation}; nothing to collect."}
        return None

    def _t_send_payment_link(self, a: dict) -> dict:
        blocked = self._collection_blocked()
        if blocked:
            return blocked
        if self.link_result:
            return {**self.link_result, "note": "link already sent on this call; not sent again"}
        if not a.get("_requested") and not self._customer_wants_link():
            return {"error": "NOT_REQUESTED", "detail": "Only send a link when the customer says they will pay now or "
                                                        "asks for one. Ask them first if you think they want one."}
        res = self._run("send_payment_link", {"loan_id": self.loan_id, "amount": int(self.amount_due)})
        if res.get("error") == "AlreadyPaid":
            self.situation = "PAID_PENDING_POSTING"
            return {"error": "AlreadyPaid", "situation": "PAID_PENDING_POSTING",
                    "detail": "A payment was received in the last 24 hours. Do not ask for money. Thank them."}
        if "error" not in res:
            self.link_result = res
        return res

    def _customer_wants_link(self) -> bool:
        last = self.customer_lines[-1] if self.customer_lines else ""
        if PAY_NOW.search(last):
            return True
        prev_agent = next((m.get("content") or "" for m in reversed(self.messages[:-1])
                           if m["role"] == "assistant" and m.get("content")), "")
        return bool(CONFIRM.search(last) and re.search(r"link", prev_agent, re.I))

    # ---------------- promise to pay: the model proposes a date; code checks it, reads it back, records on "yes"
    def _date_said(self) -> tuple[date | None, str]:
        """The date the customer named, in their own words, from the most recent utterance that names one.
        Returns (date or None, how it was understood)."""
        for line in reversed(self.customer_lines):
            d, how = self._date_in(line)
            if how != "none":
                return d, how
        return None, "none"

    def _date_in(self, line: str) -> tuple[date | None, str]:
        """The date one utterance names: (date, how) / (None, 'unparsed') / (None, 'none')."""
        m = IN_N_DAYS.search(line)
        if m:
            raw = (m.group(1) or m.group(3) or "").lower()
            n = int(raw) if raw.isdigit() else HINDI_NUM.get(raw)
            if n:
                return self.today + timedelta(days=n), f"in {n} days"
        if REL_PARSO.search(line):
            return self.today + timedelta(days=2), "parso / day after tomorrow"
        if REL_KAL.search(line):
            return self.today + timedelta(days=1), "kal / tomorrow"
        m = DAY_OF_MONTH.search(line)
        if m:
            raw = (m.group(1) or m.group(3) or "").lower()
            day = int(raw) if raw.isdigit() else HINDI_NUM.get(raw)
            if day and 1 <= day <= 31:
                return self._next_day_of_month(day), f"the {day} of the month"
        m = WEEKDAY_RE.search(line)
        if m:
            wd = WEEKDAYS[m.group(1).lower()]
            return self.today + timedelta(days=(wd - self.today.weekday()) % 7), m.group(1)
        if OTHER_DATE.search(line):
            return None, "unparsed"
        if REL_AAJ.search(line) and not NEGATED.search(line):
            return self.today, "aaj / today"
        return None, "none"

    def _next_day_of_month(self, day: int) -> date:
        y, m = self.today.year, self.today.month
        for _ in range(3):
            try:
                d = date(y, m, day)
                if d >= self.today:
                    return d
            except ValueError:
                pass
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return self.today + timedelta(days=400)

    def _spoken_with_label(self, d: date) -> str:
        label = {0: {"en": "today", "hi": "aaj", "hi-en": "aaj"}, 1: {"en": "tomorrow", "hi": "kal", "hi-en": "kal"},
                 2: {"en": "the day after tomorrow", "hi": "parso", "hi-en": "parso"}}.get((d - self.today).days)
        return (label[self.lang] + ", " if label else "") + _spoken_date(d, self.lang)

    def _t_propose_promise_date(self, a: dict) -> dict:
        blocked = self._collection_blocked()
        if blocked:
            return blocked
        if self.ptp_result:
            return {**self.ptp_result, "note": "promise already recorded on this call"}
        try:
            d = date.fromisoformat(str(a.get("ptp_date", "")).strip()[:10])
        except ValueError:
            return {"error": "BAD_DATE", "detail": "ptp_date must be YYYY-MM-DD from the calendar in your instructions."}
        latest = self.today + timedelta(days=MAX_PTP_DAYS)
        said, how = self._date_said()
        if said is not None and d != said:
            self.events.append(f"ptp_date_corrected:{d}->{said}")
            if said > latest:
                return {"error": "OUTSIDE_WINDOW",
                        "detail": f"The customer said {how}, which is {said.isoformat()}: more than {MAX_PTP_DAYS} days away. "
                                  f"Do not record it. Ask politely for a date on or before {_spoken_date(latest, self.lang)}."}
            return {"error": "DATE_MISMATCH",
                    "detail": f"The customer said {how}, which is {said.isoformat()} ({_spoken_date(said, self.lang)}), "
                              f"not {d.isoformat()}. Propose {said.isoformat()}."}
        if d < self.today or d > latest:
            return {"error": "OUTSIDE_WINDOW",
                    "detail": f"{d.isoformat()} is outside {self.today.isoformat()} .. {latest.isoformat()}. Nothing was "
                              f"recorded. Ask the customer for a date on or before {_spoken_date(latest, self.lang)}."}
        self.pending_ptp = d
        self.pending_at = len(self.customer_lines)
        amt = f"{int(self.amount_due):,}"
        when = self._spoken_with_label(d)
        readback = {"en": f"Just to confirm: you will pay {amt} rupees on {when}. Is that right?",
                    "hi": f"Main confirm kar leti hoon: aap {when} ko {amt} rupaye pay karenge. Sahi hai?",
                    "hi-en": f"Ek baar confirm kar loon: aap {when} ko {amt} rupaye pay karenge. Sahi hai?"}[self.lang]
        self.turn_tail = readback
        return {"status": "READ_BACK_SAID", "said_to_customer": readback,
                "instructions": "The read-back above has been said. Stop and wait for the customer's answer."}

    def _t_record_promise_to_pay(self, a: dict) -> dict:
        blocked = self._collection_blocked()
        if blocked:
            return blocked
        if self.ptp_result:
            return {**self.ptp_result, "note": "promise already recorded on this call; not recorded again"}
        want = a.get("ptp_date")
        if self.pending_ptp is None or (want and str(want)[:10] != self.pending_ptp.isoformat()):
            # Never record a date the customer has not heard and agreed to: turn this into a read-back.
            self.events.append("record_without_readback->propose")
            return self._t_propose_promise_date({"ptp_date": want or ""})
        if len(self.customer_lines) <= self.pending_at:
            return {"error": "NOT_CONFIRMED", "detail": "Wait for the customer to confirm the read-back first."}
        return self._commit_ptp()

    def _commit_ptp(self) -> dict:
        d = self.pending_ptp
        res = self._run("record_promise_to_pay", {"loan_id": self.loan_id, "ptp_date": d.isoformat(),
                                                  "amount": int(self.amount_due)})
        if "error" in res:
            self.pending_ptp = None
            return res
        self.ptp_result = res
        self.pending_ptp = None
        amt = f"{int(self.amount_due):,}"
        when = _spoken_date(d, self.lang)
        self.turn_tail = {"en": f"Thank you, I've noted your promise to pay {amt} rupees on {when}. Is there anything else?",
                          "hi": f"Dhanyavaad, maine note kar liya hai ki aap {when} ko {amt} rupaye pay karenge. Kya aur kuch?",
                          "hi-en": f"Thank you, maine note kar liya: {when} ko {amt} rupaye. Aur kuch?"}[self.lang]
        return {**res, "said_to_customer": self.turn_tail}

    def _t_schedule_callback(self, a: dict) -> dict:
        raw = str(a.get("when_ist", "")).strip()
        try:
            when = datetime.strptime(raw[:16], "%Y-%m-%d %H:%M").replace(tzinfo=IST)
        except ValueError:
            return {"error": "BAD_TIME", "detail": "when_ist must be 'YYYY-MM-DD HH:MM' (IST)."}
        if when <= self.now or not (CALLBACK_WINDOW[0] <= when.time() <= CALLBACK_WINDOW[1]):
            return {"error": "NOT_PERMITTED",
                    "detail": f"Callbacks must be in the future and between {CALLBACK_WINDOW[0]:%H:%M} and "
                              f"{CALLBACK_WINDOW[1]:%H:%M} IST. Offer the customer a time in that window."}
        args = {"when_ist": when.strftime("%Y-%m-%d %H:%M")}
        if a.get("reason"):
            args["reason"] = str(a["reason"])
        return self._run("schedule_callback", args)

    def _t_transfer_to_human(self, a: dict) -> dict:
        # Never transfer in silence: the customer hears that a person is coming.
        if self.situation != "HARDSHIP":
            self.turn_tail = self._line("transfer")
        return self._run("transfer_to_human", {"reason": str(a.get("reason") or "customer request")})

    def _t_end_call(self, a: dict) -> dict:
        outcome = a.get("outcome") or "other"
        derived = self._derive_outcome(outcome)
        if derived != outcome:
            self.events.append(f"outcome:{outcome}->{derived}")
        args = {"outcome": derived, "note": self._facts_note(a.get("note"))}
        return self._run("end_call", args)

    def _facts_note(self, model_note) -> str:
        """The note Halcyon sees. Facts come from the code; the model's note is kept only as a labelled extra."""
        f = []
        if self.situation == "PAID_PENDING_POSTING" and self.account:
            f.append(f"PAID {self.account.get('amount_paid')} at {self.account.get('last_paid_at_ist')} IST per PayKaro; "
                     f"LMS record as of {self.account.get('record_updated_at_ist')} not yet updated. Suppress calls until posted.")
        if self.ptp_result:
            f.append(f"PTP {self.ptp_result.get('ptp_id')} for {self.ptp_result.get('ptp_date')} amount {self.ptp_result.get('amount')}.")
        if self.link_result:
            f.append(f"Payment link {self.link_result.get('link_id')} sent.")
        if any(DND.search(x) for x in self.customer_lines):
            f.append("Customer asked not to be called again.")
        if self.requests:
            f.append("Customer requests for an officer: " + " | ".join(self.requests))
        if model_note and self.situation != "PAID_PENDING_POSTING":
            f.append(f"Agent note: {model_note}")
        return " ".join(f) or "No action taken."

    def _derive_outcome(self, said: str) -> str:
        """The disposition follows the facts. Halcyon's dialer uses it to decide whether to call again."""
        if self.identity == "wrong_person":
            return said if said in ("wrong_party", "callback_requested") else "wrong_party"
        if self.situation == "PAID_PENDING_POSTING":
            return "paid_pending_posting"
        if self.ptp_result:
            return "ptp_recorded"
        if self.link_result:
            return "payment_link_sent"
        if said in ("ptp_recorded", "payment_link_sent", "paid_pending_posting"):
            return "other"           # claimed something that did not happen
        return said
