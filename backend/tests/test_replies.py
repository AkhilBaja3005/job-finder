from applications_tracker import replies as r

APPS = [
    {"company": "Acme Ltd", "url": "https://jobs.example/acme/1", "status": "Applied (submitted)"},
    {"company": "Beta Labs", "url": "https://jobs.example/beta/2", "status": "Replied"},
    {"company": "Gamma", "url": "https://jobs.example/gamma/3", "status": "Applied"},
]


def msg(sender, subject, body=""):
    return {"from": sender, "subject": subject, "body": body}


def test_classify_separates_acknowledgements_rejections_and_interviews():
    assert r.classify("Thank you for applying to Acme", "We have received your application.") is None
    assert r.classify("Your application", "Unfortunately we will not be moving forward.") == "rejected"
    assert r.classify("Next steps", "We'd like to schedule a call to speak with you.") == "interview"
    assert r.classify("Offer", "We are pleased to offer you the role.") == "offer"
    assert r.classify("Quick question", "Do you have a portfolio link?") == "replied"


def test_company_matching_uses_name_domain_and_ignores_filler_words():
    assert r.mentions_company("Acme Ltd", "Recruiter <jo@acme.com>", "Hello", "")
    assert r.mentions_company("Acme Ltd", "jo@mail.example", "Your Acme application", "")
    assert not r.mentions_company("Acme Ltd", "jo@other.com", "Hello", "nothing relevant")
    assert not r.mentions_company("Ltd", "jo@ltd.com", "Hello", "")  # nothing left after filler words


def test_updates_move_forward_only_and_skip_automatic_mail():
    messages = [
        msg("jobs@acme.com", "Thank you for applying", "We have received your application"),
        msg("jo@acme.com", "Interview with Acme", "Could we schedule a call this week?"),
        msg("hr@beta.io", "Beta Labs update", "Unfortunately we are not moving forward."),   # rejected(2) vs current replied(1): later
        msg("noreply@gamma.com", "Thanks for your interest in Gamma", "Thank you for applying. We will review your application."),
    ]
    got = {u["company"]: u["stage"] for u in r.find_updates(APPS, messages)}
    assert got == {"Acme Ltd": "interview", "Beta Labs": "rejected"}


def test_an_application_already_further_along_is_not_downgraded():
    apps = [{"company": "Acme", "url": "https://x.example/1", "status": "Interview"}]
    assert r.find_updates(apps, [msg("a@acme.com", "Hello", "Quick question")]) == []


def test_fetch_reads_without_marking_read(monkeypatch):
    raw = b"From: Jo <jo@acme.com>\r\nSubject: Interview\r\nContent-Type: text/plain\r\n\r\nLet us schedule a call."
    calls = []

    class FakeIMAP:
        def __init__(self, host, timeout=None): calls.append(("connect", host))
        def login(self, u, p): calls.append(("login", u))
        def select(self, box, readonly=False): calls.append(("select", box, readonly))
        def search(self, *a): return "OK", [b"1 2"]
        def fetch(self, mid, spec): calls.append(("fetch", spec)); return "OK", [(b"1", raw), b")"]
        def logout(self): calls.append(("logout",))

    monkeypatch.setattr(r.imaplib, "IMAP4_SSL", FakeIMAP)
    out = r.fetch_messages("imap.example.com", "me@example.com", "app-password", days=7)
    assert len(out) == 2 and out[0]["subject"] == "Interview" and "schedule a call" in out[0]["body"]
    assert ("select", "INBOX", True) in calls and all("PEEK" in c[1] for c in calls if c[0] == "fetch") and calls[-1] == ("logout",)


def test_receipts_surveys_and_job_alerts_are_not_replies():
    # The mails from a real mailbox that used to be listed as replies or even "interview".
    assert r.classify("Thanks for applying to Deliveroo!", "We received your application. Our team will be in touch about next steps and the interview process.") is None
    assert r.classify("Akhil, your application was sent to SR2", "Your application was sent.") is None
    assert r.classify("Client Server Job Application Successful - AI Engineer ML LLM", "") is None
    assert r.classify("How did we do? We'd love your feedback!", "Rate your experience.") is None
    assert r.classify("Akhil, apply now to 'Software Engineer, ML Ops at Cohere'", "Jobs for you.") is None
    assert r.classify("About your application to Isomorphic Labs", "Thank you for your application. We will review your application and be in touch.") is None


def test_a_real_interview_mail_is_still_an_interview_even_if_it_thanks_you():
    assert r.classify("Thanks for applying - interview invitation", "We would like to invite you to an interview. Book a time here.") == "interview"
    assert r.classify("Next steps", "Thank you for your application. Could we schedule a call this week?") == "interview"
    assert r.classify("Your application to Acme", "Unfortunately we will not be moving forward.") == "rejected"


def test_the_same_mail_is_listed_once_when_a_company_has_several_rows():
    apps = [{"company": "Isomorphic Labs", "url": f"https://jobs.example/iso/{i}", "status": "Applied"} for i in range(5)]
    messages = [msg("hr@isomorphiclabs.com", "Interview invitation", "We would like to schedule a call.")]
    got = r.find_updates(apps, messages)
    assert len(got) == 1 and got[0]["stage"] == "interview"


def test_html_only_mail_is_read_as_text():
    import email
    from email.mime.text import MIMEText
    m = MIMEText("<html><head><style>p{}</style></head><body><p>Hi Akhil,</p><p>We would like to <b>schedule a call</b> with you.</p></body></html>", "html")
    text = r.plain_text(email.message_from_bytes(m.as_bytes()))
    assert "schedule a call" in text and "<" not in text and "p{}" not in text
    assert r.classify("Your application", text) == "interview"


def test_plain_part_is_preferred_over_html():
    import email
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    m = MIMEMultipart("alternative")
    m.attach(MIMEText("plain version", "plain")); m.attach(MIMEText("<p>html version</p>", "html"))
    assert r.plain_text(email.message_from_bytes(m.as_bytes())) == "plain version"
