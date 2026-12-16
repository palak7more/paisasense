"""Money safety: warning signs in a message someone sent you.

This only looks for common signs of payment scams in India. It cannot prove a
message is safe or that it is a fraud: the page says so every time.
"""

import re
from dataclasses import dataclass


@dataclass
class Sign:
    title: str
    why: str


RULES = [
    (r"\b(otp|one[- ]time password|cvv|upi pin|\bpin\b|mpin|password)\b",
     Sign("Asks for an OTP, PIN, CVV or password",
          "Banks, UPI apps and the police never ask for these. Anyone who asks is trying to take your money.")),
    (r"\b(scan|qr)\b.*\b(receive|get|refund|cashback|prize)\b|\b(receive|get|refund|cashback|prize)\b.*\b(scan|qr)\b",
     Sign("Scan a QR code to receive money",
          "You never scan a QR code or enter your PIN to receive money. Scanning and entering a PIN always sends money.")),
    (r"\b(collect request|approve (the )?request|accept (the )?request|request money)\b",
     Sign("Asks you to approve a payment request",
          "Approving a UPI collect request sends money from your account. Decline requests you did not expect.")),
    (r"\b(kyc|pan|aadhaar)\b.*\b(update|expire|expired|block|blocked|suspend|link)\b|\b(update|expire|expired|block|blocked|suspend)\b.*\b(kyc|pan|aadhaar)\b",
     Sign("KYC, PAN or Aadhaar 'update' with a threat",
          "Banks do KYC at the branch or in their own app. Messages saying your account will be blocked are a common scam.")),
    (r"\b(lottery|won|winner|prize|lucky draw|jackpot|gift card|cashback of)\b",
     Sign("You 'won' a prize or lottery",
          "Real prizes never ask you to pay a fee, tax or 'processing charge' first.")),
    (r"\b(anydesk|teamviewer|quicksupport|screen ?share|remote access|rustdesk)\b",
     Sign("Asks you to install a screen-sharing app",
          "These apps let a stranger see your screen, OTPs and PIN. Never install one because someone on a call asks.")),
    (r"\b(electricity|power)\b.*\b(disconnect|cut|tonight)\b",
     Sign("Electricity will be cut 'tonight'",
          "Power companies do not message a private number asking you to call or pay. Pay only through the official app or website.")),
    (r"\b(urgent|immediately|within \d+ ?(hours?|hrs|minutes?|mins)|today only|last chance|act now)\b",
     Sign("Creates panic or a deadline",
          "Scammers rush you so you do not stop to check. Take your time and call the official number yourself.")),
    (r"\b(customs|parcel|courier|fedex|drugs|narcotics|cbi|police|arrest|digital arrest)\b",
     Sign("Police, customs or a parcel 'case'",
          "There is no such thing as a 'digital arrest'. Officials do not ask for money over a video call.")),
    (r"\b(part[- ]time job|work from home|like (videos|youtube)|rate (hotels|products)|task)\b.*\b(earn|pay|daily|₹|rs)\b",
     Sign("Easy online job or 'tasks' for money",
          "Task scams pay a little at first and then ask you to 'invest' to unlock bigger earnings. You will lose that money.")),
    (r"https?://|www\.|bit\.ly|tinyurl|\.apk\b",
     Sign("Has a link or app file",
          "Do not open links or install .apk files from messages. Type the official website yourself.")),
    (r"\b(wrong(ly)? (sent|transfer|credited)|sent by mistake|return (the|my) money)\b",
     Sign("'Money sent to you by mistake'",
          "Check your bank balance in your bank's own app first. Fake 'credited' messages are used to make you send money back.")),
]


def check_message(text: str) -> list[Sign]:
    lower = text.lower()
    return [sign for pattern, sign in RULES if re.search(pattern, lower)]


TIPS = [
    ("Your UPI PIN is only for paying", "You never need your PIN, a QR scan or an 'approve' tap to receive money."),
    ("Never share an OTP", "Not with the bank, a delivery person, customer care or the police. An OTP is your signature."),
    ("Check who you are paying", "UPI apps show the registered name before you pay. If it does not match, stop."),
    ("Find support numbers yourself", "Search results and social media can show fake customer care numbers. Use the number on your card or the official app."),
    ("No screen sharing", "Do not install AnyDesk, TeamViewer or similar apps when a caller asks."),
    ("Lost money to fraud? Act fast", "Call the national cybercrime helpline 1930 and report at cybercrime.gov.in as soon as you can, then tell your bank."),
]
