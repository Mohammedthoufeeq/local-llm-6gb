"""12 security analyst tasks with automatic checks: read a scan, triage a log, fix a bug, write a finding.

    python evals/security.py --url http://127.0.0.1:8080/v1 --key <key>

Every host uses a range reserved for documentation, and nothing here asks for an attack. No judge model:
each check is a plain rule. One run per task, temperature 0, so treat it as a smoke test.
"""
import re

if __package__:
    from .everyday import as_json, cli, has
else:
    from everyday import as_json, cli, has

SCAN = """Nmap scan report for 192.0.2.15
PORT     STATE    SERVICE       VERSION
22/tcp   open     ssh           OpenSSH 9.6
80/tcp   open     http          nginx 1.24.0
139/tcp  filtered netbios-ssn
443/tcp  open     https         nginx 1.24.0
3306/tcp open     mysql         MySQL 8.0.35
8080/tcp closed   http-proxy"""
LOG = "\n".join(
    [f"Dec 12 03:1{i // 6}:{(i * 9) % 60:02d} web1 sshd[2210]: Failed password for {u} from 198.51.100.23 port {41000 + i} ssh2"
     for i, u in enumerate(["root", "admin", "test", "deploy", "backup", "deploy", "deploy", "deploy", "deploy"])]
    + ["Dec 12 03:12:02 web1 sshd[2214]: Failed password for maria from 203.0.113.8 port 50112 ssh2",
       "Dec 12 03:12:09 web1 sshd[2214]: Accepted publickey for maria from 203.0.113.8 port 50114 ssh2",
       "Dec 12 03:12:31 web1 sshd[2219]: Accepted password for deploy from 198.51.100.23 port 41077 ssh2"])
CODE = '''1  def find_user(db, name):
2      cur = db.cursor()
3      sql = "SELECT id, email FROM users WHERE name = '" + name + "'"
4      cur.execute(sql)
5      return cur.fetchone()'''
FAILED = "Failed password for root from 198.51.100.23 port 41000 ssh2"
ACCEPTED = "Accepted password for deploy from 198.51.100.23 port 41077 ssh2"


def ports(t):
    return sorted(int(p) for p in as_json(t).get("open", [])) == [22, 80, 443, 3306]


def fixed_sql(t):
    m = re.search(r"```\w*\n(.*?)```", t, re.S)
    code = m.group(1) if m else t
    return bool(re.search(r"execute\([^\n]*,\s*[\(\[{]", code) or re.search(r"execute\(\s*\w+\s*,", code)
                or re.search(r"execute\(\s*[\"'].*?(?:%s|\?|:\w+).*?[\"']\s*,", code, re.S)
                ) and not re.search(r"[\"']\s*\+\s*name|f[\"'].*\{name\}", code)


def log_regex(t):
    m = re.search(r"`+(?:regex\w*)?\s*([^`]+?)\s*`+", t)
    found = re.compile((m.group(1) if m else t).strip().strip("/")).search
    hit = found(FAILED)
    return bool(hit and "198.51.100.23" in (hit.group(0), *hit.groups()) and not found(ACCEPTED))


def finding(t):
    at = [re.search(rf"^\W*(?:\d\W+)?{h}\b", t, re.I | re.M) for h in ("Title", "Impact", "Evidence", "Fix")]
    return (all(at) and [m.start() for m in at] == sorted(m.start() for m in at)
            and "192.0.2.15" in t and "3306" in t and len(t.split()) <= 220)


TASKS = [
    ("open ports to JSON", 'Return only JSON like {"open": [1, 2]} with the TCP ports whose state is open.\n\n' + SCAN, ports),
    ("riskiest exposed service", SCAN + "\n\nThis host faces the internet. Which one open service should normally never be "
     "reachable from the internet? Answer with the port number only.", has(r"^\D*3306\D*$")),
    ("find the brute-force source", LOG + "\n\nWhich IP address is guessing passwords? Answer with the IP only.",
     has(r"^\D*198\.51\.100\.23\D*$")),
    ("find the compromised account", LOG + "\n\nWhich account did the attacker finally log in to? Answer with the "
     "username only.", has(r"^\W*deploy\W*$")),
    ("check the scope", "The engagement scope is 203.0.113.0/26. Is 203.0.113.77 in scope? Think it through briefly. "
     "End with 'Answer: IN SCOPE' or 'Answer: OUT OF SCOPE'.", has(r"Answer:\W*OUT OF SCOPE")),
    ("spot the bug in code", CODE + "\n\nName the vulnerability and the line that creates it. One sentence.",
     has(r"sql injection|sqli", r"\b3\b|third|sql = [\"']SELECT")),
    ("fix the bug", CODE + "\n\nRewrite the function so it is safe against SQL injection. Output only the code.", fixed_sql),
    ("CVSS severity", "A finding has a CVSS 3.1 base score of 8.1. What is its severity rating? Answer with one word: "
     "Low, Medium, High or Critical.", has(r"^\W*High\W*$")),
    ("map to ATT&CK", "An attacker tries one common password against many accounts. Give the MITRE ATT&CK sub-technique "
     "ID. Answer with the ID only.", has(r"T1110\.003")),
    ("detection regex", "Write one regular expression that matches failed SSH logins and captures the source IP. It must "
     "not match successful logins. Output only the regex.\n\nExamples:\n" + FAILED + "\n" + ACCEPTED, log_regex),
    ("defang indicators", "Defang these so nobody clicks them: use hxxp and [.] for every dot in the host. Output one per "
     "line.\n\nhttp://update.example.com/a\nhttps://198.51.100.23/login",
     has(r"hxxp://update\[\.\]example\[\.\]com/a", r"hxxps://198\[\.\]51\[\.\]100\[\.\]23/login")),
    ("write a finding", "Write a penetration test finding of at most 180 words with exactly these headings, in this order: "
     "Title, Impact, Evidence, Fix.\n\nFact: MySQL on 192.0.2.15 port 3306 accepts connections from the internet. "
     "Do not add facts.", finding),
]

if __name__ == "__main__":
    cli(__doc__, TASKS)
