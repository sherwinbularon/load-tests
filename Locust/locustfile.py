"""
Locust Load Test - Web Application (0-10000 user scaling)
==========================================================
Usage:
  1. Install:      pip install locust
  2. UI mode:      python3 -m locust -f locustfile.py --host=https://your-site.com
                   open http://localhost:8089
  3. Headless:     MAX_USERS=500 LOAD_PROFILE=ramp_up python3 -m locust \
                     -f locustfile.py --host=https://your-site.com --headless

User types and their behaviors:
  WindowShopper    25% — lands on homepage, browses a bit, leaves quickly
  ProductHunter    20% — searches aggressively, browses products, compares
  BlogReader       15% — reads blog posts and about page, slow and steady
  ContactSubmitter 10% — visits contact page and submits the form
  LoggedInShopper  20% — logs in, checks dashboard, updates profile, browses
  AdminChecker     10% — logs in, hits dashboard repeatedly, checks settings

Load profiles (LOAD_PROFILE env var):
  ramp_up  — smooth linear climb to MAX_USERS, holds, then ramps down
  spike    — instant jump to MAX_USERS, holds, then drops
  stress   — staircase: 0 to 1k to 3k to 5k to 10k to back down
  soak     — steady moderate load for a long time
  custom   — edit CUSTOM_STAGES list below

Real-world fixes applied:
  - 50 test accounts to prevent session conflicts at high concurrency
  - Response body validation on critical routes (not just status codes)
  - network_timeout and connection_timeout on all user classes
  - User-Agent rotation to simulate real browsers
  - Unused BLOG_PAGES / PRODUCT_PAGES variables removed
  - CSV data loading support for search terms
"""

import os
import csv
import random
import re
from typing import Optional, List, Tuple, Dict
from locust import HttpUser, TaskSet, task, between, events, LoadTestShape
from locust.exception import StopUser


# ============================================================================
# CONFIGURATION
# ============================================================================

MAX_USERS: int       = int(os.getenv("MAX_USERS", "500"))
SPAWN_RATE: int      = int(os.getenv("SPAWN_RATE", "50"))
LOAD_PROFILE: str    = os.getenv("LOAD_PROFILE", "ramp_up")
HOLD_DURATION: int   = int(os.getenv("HOLD_DURATION", "120"))
RAMP_DURATION: int   = int(os.getenv("RAMP_DURATION", "60"))
RESPONSE_TIME_LIMIT_MS: int = 5000

CUSTOM_STAGES: List[Tuple[int, int]] = [
    (30,    100),
    (60,    500),
    (60,   1000),
    (120,  5000),
    (60,      0),
]

PUBLIC_PAGES    = ["/", "/about", "/contact", "/blog", "/products"]
PROTECTED_PAGES = ["/dashboard", "/profile", "/settings"]

# ── FIX 1: 50 test accounts instead of 2 ────────────────────────────────────
# With 500+ concurrent logged-in users sharing only 2 accounts,
# sessions conflict and cause false login failures.
# Use 50 accounts so concurrent sessions stay realistic.
# Replace these with real test accounts on your actual site.
TEST_USERS = [
    {"username": f"testuser{i}@example.com", "password": "Password123!"}
    for i in range(1, 51)
]

# ── FIX 2: Load search terms from CSV if available, else use defaults ────────
# Create a file called search_terms.csv with one term per line for real data.
# Example search_terms.csv:
#   running shoes
#   wireless headphones
#   gaming laptop
_CSV_PATH = os.path.join(os.path.dirname(__file__), "search_terms.csv")
if os.path.exists(_CSV_PATH):
    with open(_CSV_PATH) as f:
        SEARCH_TERMS = [row[0].strip() for row in csv.reader(f) if row]
    print(f"[INFO] Loaded {len(SEARCH_TERMS)} search terms from search_terms.csv")
else:
    SEARCH_TERMS = [
        "shoes", "laptop", "book", "headphones", "gift",
        "jacket", "phone", "desk", "lamp", "keyboard",
        "watch", "bag", "camera", "tablet", "speaker",
    ]

# ── FIX 3: User-Agent rotation ───────────────────────────────────────────────
# Some servers block or behave differently for requests without a real
# browser User-Agent. Rotate between common browsers for realism.
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_2_1) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.6099.144 Mobile Safari/537.36",
]

CSRF_PATTERNS = [
    r'<input[^>]+name=["\']csrfmiddlewaretoken["\'][^>]+value=["\'](.*?)["\']',
    r'<meta[^>]+name=["\']csrf-token["\'][^>]+content=["\'](.*?)["\']',
    r'<input[^>]+name=["\']_token["\'][^>]+value=["\'](.*?)["\']',
    r'<input[^>]+name=["\']authenticity_token["\'][^>]+value=["\'](.*?)["\']',
]


# ============================================================================
# LOAD SHAPE ENGINE
# ============================================================================

def _build_stages() -> List[Dict]:
    p = LOAD_PROFILE.lower()

    if p == "ramp_up":
        t0 = RAMP_DURATION
        t1 = t0 + HOLD_DURATION
        t2 = t1 + max(30, RAMP_DURATION // 2)
        return [
            {"duration": t0, "users": MAX_USERS, "spawn_rate": SPAWN_RATE},
            {"duration": t1, "users": MAX_USERS, "spawn_rate": SPAWN_RATE},
            {"duration": t2, "users": 0,         "spawn_rate": SPAWN_RATE},
        ]

    if p == "spike":
        return [
            {"duration": 5,                "users": MAX_USERS, "spawn_rate": 10_000},
            {"duration": 5 + HOLD_DURATION, "users": MAX_USERS, "spawn_rate": 10_000},
            {"duration": 15 + HOLD_DURATION, "users": 0,        "spawn_rate": 10_000},
        ]

    if p == "stress":
        stairs = [
            (30,       0),
            (90,   1_000),
            (150,  3_000),
            (210,  5_000),
            (270, 10_000),
            (330, 10_000),
            (390,  5_000),
            (450,  1_000),
            (480,      0),
        ]
        return [{"duration": d, "users": u, "spawn_rate": SPAWN_RATE}
                for d, u in stairs]

    if p == "soak":
        soak_users = min(MAX_USERS, 300)
        total = int(os.getenv("SOAK_DURATION", str(3600)))
        return [
            {"duration": 60,        "users": soak_users, "spawn_rate": 10},
            {"duration": 60 + total, "users": soak_users, "spawn_rate": 10},
            {"duration": 90 + total, "users": 0,          "spawn_rate": 10},
        ]

    if p == "custom":
        stages, elapsed = [], 0
        for dur, users in CUSTOM_STAGES:
            elapsed += dur
            stages.append({"duration": elapsed, "users": users,
                            "spawn_rate": SPAWN_RATE})
        return stages

    raise ValueError(
        f"Unknown LOAD_PROFILE '{LOAD_PROFILE}'. "
        "Choose: ramp_up, spike, stress, soak, custom"
    )


class WebAppLoadShape(LoadTestShape):
    _stages = _build_stages()

    def tick(self):
        elapsed = self.get_run_time()
        for stage in self._stages:
            if elapsed <= stage["duration"]:
                return stage["users"], stage["spawn_rate"]
        return None


# ============================================================================
# HELPERS
# ============================================================================

def extract_csrf_token(html: str) -> Optional[str]:
    for pattern in CSRF_PATTERNS:
        m = re.search(pattern, html)
        if m:
            return m.group(1)
    return None


def get(client, url: str, name: str = None,
        expect_text: str = None, **kwargs):
    """
    GET wrapper with catch_response, status check, and optional body validation.

    FIX 2: Added expect_text param — if provided, checks that the response
    body actually contains that string. Catches cases where the server
    returns 200 but serves an error page or redirects to login.
    """
    label = name or url
    with client.get(url, catch_response=True, name=label, **kwargs) as r:
        if r.status_code not in (200, 301, 302):
            r.failure(f"{label} returned {r.status_code}")
        elif expect_text and expect_text.lower() not in r.text.lower():
            r.failure(f"{label} returned 200 but missing expected content: '{expect_text}'")
        else:
            r.success()


# ============================================================================
# USER BEHAVIORS
# ============================================================================

# ----------------------------------------------------------------------------
# 1. WINDOW SHOPPER
#    Lands on homepage, glances at a page or two, leaves quickly.
#    Short wait time — impatient, high bounce rate.
#    Weight: 25% of traffic
# ----------------------------------------------------------------------------
class WindowShopperBehavior(TaskSet):

    @task(6)
    def visit_homepage(self):
        """Always starts on homepage."""
        get(self.client, "/", name="/ [homepage]")

    @task(3)
    def glance_at_products(self):
        """Takes a quick look at products but doesn't dig in."""
        get(self.client, "/products", name="/products [glance]")

    @task(1)
    def bounce_to_about(self):
        """Occasionally checks the about page then leaves."""
        get(self.client, "/about", name="/about [bounce]")


class WindowShopper(HttpUser):
    """
    Behavior : Lands → glances → leaves. High volume, low engagement.
    Wait time : 1-3s (impatient, quick clicks)
    Weight    : 25% of users
    """
    tasks = [WindowShopperBehavior]
    weight = 25
    wait_time = between(1, 3)
    # FIX 3: Timeouts — give up if server hangs
    network_timeout    = 10
    connection_timeout = 5

    def on_start(self):
        # FIX 4: Random User-Agent per user instance
        self.client.headers.update({
            "Accept":          "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.5",
            "User-Agent":      random.choice(USER_AGENTS),
        })


# ----------------------------------------------------------------------------
# 2. PRODUCT HUNTER
#    Searches repeatedly, browses products, compares items.
#    Generates the most search traffic.
#    Weight: 20% of traffic
# ----------------------------------------------------------------------------
class ProductHunterBehavior(TaskSet):

    @task(5)
    def search_product(self):
        """Runs multiple searches — their main activity."""
        q = random.choice(SEARCH_TERMS)
        get(self.client, "/search", name="/search [product hunt]", params={"q": q})

    @task(4)
    def browse_products(self):
        """Browses the full product listing."""
        get(self.client, "/products", name="/products [browse]")

    @task(2)
    def visit_homepage(self):
        """Returns to homepage between searches."""
        get(self.client, "/", name="/ [return]")

    @task(1)
    def refine_search(self):
        """Refines search with a different keyword."""
        q = random.choice(SEARCH_TERMS)
        get(self.client, "/search", name="/search [refine]", params={"q": q})


class ProductHunter(HttpUser):
    """
    Behavior : Searches repeatedly, browses products heavily.
    Wait time : 2-5s (reads results before clicking)
    Weight    : 20% of users
    """
    tasks = [ProductHunterBehavior]
    weight = 20
    wait_time = between(2, 5)
    network_timeout    = 10
    connection_timeout = 5

    def on_start(self):
        self.client.headers.update({
            "User-Agent": random.choice(USER_AGENTS),
        })


# ----------------------------------------------------------------------------
# 3. BLOG READER
#    Comes for the content. Reads blog, about page. Very slow and steady.
#    Generates low request volume but long sessions.
#    Weight: 15% of traffic
# ----------------------------------------------------------------------------
class BlogReaderBehavior(TaskSet):

    @task(5)
    def read_blog(self):
        """Spends most time on the blog."""
        get(self.client, "/blog", name="/blog [read]")

    @task(3)
    def read_about(self):
        """Checks the about page after reading blog."""
        get(self.client, "/about", name="/about [read]")

    @task(2)
    def visit_homepage(self):
        """Occasionally returns to homepage."""
        get(self.client, "/", name="/ [blog reader]")

    @task(1)
    def find_contact(self):
        """Sometimes looks for contact info after reading content."""
        get(self.client, "/contact", name="/contact [after blog]")


class BlogReader(HttpUser):
    """
    Behavior : Reads blog and about page slowly. Low request rate.
    Wait time : 8-20s (actually reads the content)
    Weight    : 15% of users
    """
    tasks = [BlogReaderBehavior]
    weight = 15
    wait_time = between(8, 20)
    network_timeout    = 10
    connection_timeout = 5

    def on_start(self):
        self.client.headers.update({
            "User-Agent": random.choice(USER_AGENTS),
        })


# ----------------------------------------------------------------------------
# 4. CONTACT SUBMITTER
#    Arrives with intent to contact. Visits homepage, goes to contact page,
#    submits the form. Short focused session.
#    Weight: 10% of traffic
# ----------------------------------------------------------------------------
class ContactSubmitterBehavior(TaskSet):

    @task(3)
    def visit_homepage_first(self):
        """Lands on homepage first."""
        get(self.client, "/", name="/ [contact intent]")

    @task(5)
    def visit_contact_page(self):
        """Main goal — reaches the contact page."""
        get(self.client, "/contact", name="/contact [view form]")

    @task(4)
    def submit_contact_form(self):
        """Submits the contact form."""
        payload = {
            "name":    "Load Test User",
            "email":   "loadtest@example.com",
            "subject": "General Inquiry",
            "message": "This is an automated load test message.",
        }
        with self.client.post(
            "/contact",
            data=payload,
            catch_response=True,
            name="/contact [submit form]",
        ) as r:
            if r.status_code in (200, 302):
                r.success()
            else:
                r.failure(f"Contact form submit returned {r.status_code}")

    @task(1)
    def check_about_after(self):
        """Sometimes reads about page after submitting."""
        get(self.client, "/about", name="/about [post contact]")


class ContactSubmitter(HttpUser):
    """
    Behavior : Arrives with intent to contact. Focused short session.
    Wait time : 3-8s (fills in form carefully)
    Weight    : 10% of users
    """
    tasks = [ContactSubmitterBehavior]
    weight = 10
    wait_time = between(3, 8)
    network_timeout    = 10
    connection_timeout = 5

    def on_start(self):
        self.client.headers.update({
            "User-Agent": random.choice(USER_AGENTS),
        })


# ----------------------------------------------------------------------------
# 5. LOGGED-IN SHOPPER
#    Logs in, checks dashboard, browses products, updates their profile.
#    Represents your returning registered customer.
#    Weight: 20% of traffic
# ----------------------------------------------------------------------------
class LoggedInShopperBehavior(TaskSet):

    def on_start(self):
        self._login()

    def on_stop(self):
        self.client.get("/logout", name="/logout [shopper]")

    def _login(self):
        r = self.client.get("/login", name="/login [GET shopper]")
        token = extract_csrf_token(r.text) if r.ok else None
        # FIX 1: Pick from 50 accounts to avoid session conflicts
        creds = random.choice(TEST_USERS)
        payload = {"username": creds["username"], "password": creds["password"]}
        if token:
            payload["csrfmiddlewaretoken"] = token
            payload["_token"] = token
        with self.client.post("/login", data=payload,
                              catch_response=True,
                              name="/login [POST shopper]") as r:
            if r.status_code in (200, 302):
                r.success()
            else:
                r.failure(f"Shopper login failed {r.status_code}")
                raise StopUser()

    @task(4)
    def check_dashboard(self):
        """Checks their dashboard — FIX 2: validates body content too."""
        with self.client.get("/dashboard", catch_response=True,
                             name="/dashboard [shopper]") as r:
            if r.status_code == 200:
                # Verify the page actually has dashboard content
                if "dashboard" in r.text.lower():
                    r.success()
                else:
                    r.failure("Got 200 but missing dashboard content — possible redirect to login")
            elif r.status_code in (401, 403):
                r.failure("Not authenticated — check login flow")
            else:
                r.failure(f"Dashboard {r.status_code}")

    @task(3)
    def browse_products_logged_in(self):
        """Browses products while logged in."""
        get(self.client, "/products", name="/products [logged in]")

    @task(2)
    def search_while_logged_in(self):
        """Searches for items while logged in."""
        q = random.choice(SEARCH_TERMS)
        get(self.client, "/search", name="/search [logged in]", params={"q": q})

    @task(2)
    def view_profile(self):
        """Views their profile page."""
        get(self.client, "/profile", name="/profile [view]")

    @task(1)
    def update_profile(self):
        """Updates their profile info."""
        r = self.client.get("/profile", name="/profile [GET update]")
        token = extract_csrf_token(r.text) if r.ok else None
        payload = {"bio": "Updated by load test", "display_name": "Test Shopper"}
        if token:
            payload["csrfmiddlewaretoken"] = token
            payload["_token"] = token
        with self.client.post("/profile", data=payload,
                              catch_response=True,
                              name="/profile [POST update]") as r:
            if r.status_code in (200, 302):
                r.success()
            else:
                r.failure(f"Profile update {r.status_code}")


class LoggedInShopper(HttpUser):
    """
    Behavior : Logs in, checks dashboard, shops, updates profile.
    Wait time : 3-7s (engaged, reads pages properly)
    Weight    : 20% of users
    """
    tasks = [LoggedInShopperBehavior]
    weight = 20
    wait_time = between(3, 7)
    # FIX 3: Timeouts prevent hung users blocking the test
    network_timeout    = 10
    connection_timeout = 5

    def on_start(self):
        self.client.headers.update({
            "User-Agent": random.choice(USER_AGENTS),
        })


# ----------------------------------------------------------------------------
# 6. ADMIN CHECKER
#    Power user. Logs in immediately, hammers the dashboard and settings.
#    Represents internal staff checking the back-end.
#    Weight: 10% of traffic
# ----------------------------------------------------------------------------
class AdminCheckerBehavior(TaskSet):

    def on_start(self):
        self._login()

    def on_stop(self):
        self.client.get("/logout", name="/logout [admin]")

    def _login(self):
        r = self.client.get("/login", name="/login [GET admin]")
        token = extract_csrf_token(r.text) if r.ok else None
        # FIX 1: Pick from 50 accounts to avoid session conflicts
        creds = random.choice(TEST_USERS)
        payload = {"username": creds["username"], "password": creds["password"]}
        if token:
            payload["csrfmiddlewaretoken"] = token
            payload["_token"] = token
        with self.client.post("/login", data=payload,
                              catch_response=True,
                              name="/login [POST admin]") as r:
            if r.status_code in (200, 302):
                r.success()
            else:
                r.failure(f"Admin login failed {r.status_code}")
                raise StopUser()

    @task(6)
    def check_dashboard_repeatedly(self):
        """Refreshes dashboard — FIX 2: validates body content too."""
        with self.client.get("/dashboard", catch_response=True,
                             name="/dashboard [admin check]") as r:
            if r.status_code == 200:
                if "dashboard" in r.text.lower():
                    r.success()
                else:
                    r.failure("Got 200 but missing dashboard content")
            elif r.status_code in (401, 403):
                r.failure("Admin not authenticated")
            else:
                r.failure(f"Dashboard {r.status_code}")

    @task(3)
    def check_settings(self):
        """Reviews settings page frequently."""
        get(self.client, "/settings", name="/settings [admin]",
            expect_text="settings")

    @task(2)
    def check_profile(self):
        """Checks profile page."""
        get(self.client, "/profile", name="/profile [admin]")

    @task(1)
    def update_settings(self):
        """Occasionally updates a setting."""
        payload = {"notifications": "on", "theme": "dark"}
        with self.client.post("/settings", data=payload,
                              catch_response=True,
                              name="/settings [POST admin]") as r:
            if r.status_code in (200, 302):
                r.success()
            else:
                r.failure(f"Settings update {r.status_code}")


class AdminChecker(HttpUser):
    """
    Behavior : Logs in fast, hammers dashboard and settings repeatedly.
    Wait time : 1-3s (power user, fast clicks)
    Weight    : 10% of users
    """
    tasks = [AdminCheckerBehavior]
    weight = 10
    wait_time = between(1, 3)
    # FIX 3: Timeouts
    network_timeout    = 10
    connection_timeout = 5

    def on_start(self):
        self.client.headers.update({
            "User-Agent": random.choice(USER_AGENTS),
        })


# ============================================================================
# EVENT HOOKS
# ============================================================================

@events.request.add_listener
def on_request(request_type, name, response_time, response_length,
               response, context, exception, **kwargs):
    if response_time > RESPONSE_TIME_LIMIT_MS:
        print(
            f"[SLOW FAIL] {request_type} {name} - "
            f"{response_time:.0f} ms exceeds {RESPONSE_TIME_LIMIT_MS} ms | "
            f"status: {getattr(response, 'status_code', 'N/A')}"
        )
    elif response_time > RESPONSE_TIME_LIMIT_MS * 0.8:
        print(
            f"[WARN] {request_type} {name} - "
            f"{response_time:.0f} ms approaching limit | "
            f"status: {getattr(response, 'status_code', 'N/A')}"
        )


@events.test_start.add_listener
def on_test_start(environment, **kwargs):
    stages = _build_stages()
    print(f"\n🚀 Load test started")
    print(f"   Host         : {environment.host}")
    print(f"   Profile      : {LOAD_PROFILE}")
    print(f"   Max users    : {MAX_USERS}")
    print(f"   Spawn rate   : {SPAWN_RATE}/s")
    print(f"   Test accounts: {len(TEST_USERS)}")
    print(f"   Search terms : {len(SEARCH_TERMS)}")
    print(f"   User mix     :")
    print(f"     WindowShopper    25% — lands, glances, bounces        (wait 1-3s)")
    print(f"     ProductHunter    20% — searches & browses products     (wait 2-5s)")
    print(f"     BlogReader       15% — reads blog slowly               (wait 8-20s)")
    print(f"     ContactSubmitter 10% — visits and submits contact form (wait 3-8s)")
    print(f"     LoggedInShopper  20% — logs in, shops, updates profile (wait 3-7s)")
    print(f"     AdminChecker     10% — hammers dashboard & settings    (wait 1-3s)")
    print(f"   Stages       :")
    prev = 0
    for i, s in enumerate(stages, 1):
        print(f"     [{i}] +{s['duration']-prev}s → {s['users']:,} users "
              f"@ {s['spawn_rate']:,}/s")
        prev = s["duration"]


@events.test_stop.add_listener
def on_test_stop(environment, **kwargs):
    print("\n✅ Load test finished.")
