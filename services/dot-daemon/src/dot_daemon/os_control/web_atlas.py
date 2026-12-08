"""Web Application Atlas & Specialist Playbooks (India + Global).

Gives Dot expert domain knowledge of WHERE key controls live, HOW to compare
prices/options across platforms (Top 3 choices -> auto-fill -> STOP before manual
payment), and WHICH direct comparison URLs eliminate slow blind clicking.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional
import urllib.parse


@dataclass(frozen=True)
class WebPlaybook:
    domain: str
    category: str  # "train" | "flight" | "cinema" | "cab" | "food" | "shopping" | "research" | "productivity"
    title: str
    search_url_template: str
    selectors_hint: str
    flow_steps: str
    payment_boundary: str


WEB_ATLAS: tuple[WebPlaybook, ...] = (
    WebPlaybook(
        domain="confirmtkt.com",
        category="train",
        title="ConfirmTkt Trains",
        search_url_template="https://www.confirmtkt.com/rbooking-d/",
        selectors_hint="From / To clickable station cards (click 'From' or 'To' label/box to reveal 'Search for a station/city' input, or use `browser.select_autocomplete`), Departure Date card, SEARCH CTA, Train availability cards.",
        flow_steps="1) Prefer ConfirmTkt/Ixigo first to compare live train prices & seat availability cleanly; 2) If 'From'/'To' shows as clickable text/box without an input, use `browser.select_autocomplete` targeting that element/coords (or click 'From'/'To' first to open the station search box, then `browser.select_autocomplete`), pick date from calendar, click SEARCH; 3) Present top 3 trains (Time / Class / Fare / Availability) as 1-click chips, then prefill up to payment.",
        payment_boundary="Proceed to Pay / UPI / Payment gateway -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="irctc.co.in",
        category="train",
        title="IRCTC eTicketing",
        search_url_template="https://www.irctc.co.in/nget/train-search",
        selectors_hint="Language modal (`English`/`OK`), From/To Angular `<p-autocomplete>` inputs, Journey Date, Search Trains button.",
        flow_steps="1) Clear Language/Alert modal first; 2) Fill From & To using `browser.select_autocomplete` with full station code (`NDLS`, `PNBE`); 3) Click Search Trains -> present top 3 trains as chips -> hand off cleanly at IRCTC Login/CAPTCHA (`Continue Booking`), then fill passenger details up to Payment.",
        payment_boundary="Make Payment / BHIM UPI / Pay & Book -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="ixigo.com",
        category="train",
        title="Ixigo Trains & Flights",
        search_url_template="https://www.ixigo.com/trains",
        selectors_hint="From/To station/airport inputs, Departure Date picker, Search CTA, Sort (Fastest / Cheapest).",
        flow_steps="Use `browser.select_autocomplete` for Origin & Destination, set date, trigger Search, compare top 3 cheapest/fastest options as chips before proceeding to traveller page.",
        payment_boundary="Pay / Proceed to Pay -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="google.com",
        category="flight",
        title="Google Flights",
        search_url_template="https://www.google.com/travel/flights?q={query}",
        selectors_hint="Where from / Where to inputs, Departure/Return dates, Best departing flights list sorted by Price/Duration.",
        flow_steps="Open direct query URL `google.com/travel/flights?q=flights+from+X+to+Y+on+DATE` so results load immediately in 1 step, compare Top 3 airlines (Fare / Stops / Duration), let Admin pick via chip, then click booking partner link (MMT/Ixigo/Airline) up to payment.",
        payment_boundary="Booking partner checkout/Pay -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="makemytrip.com",
        category="flight",
        title="MakeMyTrip Flights / Hotels / Trains",
        search_url_template="https://www.makemytrip.com/flights/",
        selectors_hint="Login popup close (`×`), FromCity/ToCity inputs, Departure calendar, Search button, Fare filters.",
        flow_steps="Dismiss login/promo modal (`×`) first, fill From/To via `browser.select_autocomplete`, click Search, compare top 3 flights/hotels (Price / Time / Rating), fill guest details after chip choice.",
        payment_boundary="Continue to Payment / Book Now -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="bookmyshow.com",
        category="cinema",
        title="BookMyShow Movies & Events",
        search_url_template="https://in.bookmyshow.com/explore/movies",
        selectors_hint="Select City modal (`Delhi-NCR`, `Patna`, `Mumbai`, etc.), Search bar (`Search for Movies, Events`), Book tickets button, Showtime green/orange pills, Seat quantity (`How many seats?`).",
        flow_steps="1) Select city if city picker pops up; 2) Search movie name & click result; 3) Compare Top 3 theatre + showtime + ticket price options as 1-click chips (`status='ask_admin'`); 4) Select seats after approval and advance to Payment screen.",
        payment_boundary="Proceed to Pay / Convenience Fee summary -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="uber.com",
        category="cab",
        title="Uber Ride Booking",
        search_url_template="https://m.uber.com/go/home",
        selectors_hint="Pickup location input, Dropoff destination input, Ride cards (Uber Go, Premier, Auto, Moto) with live INR/USD fare & ETA.",
        flow_steps="Set Pickup & Dropoff via `browser.select_autocomplete`, read ride tiers & ETAs, show top 3 options (Go / Auto / Premier with fare & ETA) as chips, select chosen ride, and pause with Tier 2 CONFIRM before `Request Uber`.",
        payment_boundary="Request Ride / Confirm Pickup -> STOP strictly via Tier 2 CONFIRM.",
    ),
    WebPlaybook(
        domain="swiggy.com",
        category="food",
        title="Swiggy Food Delivery",
        search_url_template="https://www.swiggy.com/search?query={query}",
        selectors_hint="Location bar (check saved Home/Work address), Search dishes/restaurants, Restaurant cards (Rating ★, ETA mins, Cost for two), ADD button, Customization modal, View Cart / Checkout.",
        flow_steps="1) Verify delivery address is already set (ask only if missing); 2) Search dish directly via `swiggy.com/search?query=...`; 3) Compare Top 3 dishes/restaurants (Price / Rating / Delivery ETA) as clickable chips (`status='ask_admin'`); 4) Click ADD + View Cart -> Checkout -> STOP at payment.",
        payment_boundary="Proceed to Pay / Place Order -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="zomato.com",
        category="food",
        title="Zomato Food Delivery",
        search_url_template="https://www.zomato.com/search?q={query}",
        selectors_hint="Delivery location selector, Search for restaurant/cuisine/dish, Delivery Tab cards (Rating, Price, ETA), Order Online menu `Add +`, Checkout.",
        flow_steps="Verify city/address, search dish, show Top 3 restaurant+price+ETA options as chips, add chosen item to cart, navigate to Cart/Checkout, and stop at Payment.",
        payment_boundary="Place Order / Pay Now -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="amazon.in",
        category="shopping",
        title="Amazon Shopping (India / Global)",
        search_url_template="https://www.amazon.in/s?k={query}",
        selectors_hint="`#twotabsearchtextbox` search box, Sort dropdown (`Avg. Customer Review` / `Price: Low to High`), Product cards (title, INR price, rating, Prime badge), Size/Color variant swatches, `#add-to-cart-button`, `#buy-now-button`.",
        flow_steps="1) Open `amazon.in/s?k=...` directly (1 step!); 2) Read Top 3 best-value products (Price / Rating / Delivery) & show as 1-click chips (`status='ask_admin'`); 3) Open chosen item, pick requested Size/Color (or ask size chip if clothing), click Add to Cart / Proceed to Checkout -> STOP at payment.",
        payment_boundary="Place Your Order / Proceed to Buy payment screen -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="flipkart.com",
        category="shopping",
        title="Flipkart Shopping",
        search_url_template="https://www.flipkart.com/search?q={query}",
        selectors_hint="Login modal close (`✕`), Search box (`Search for products, brands and more`), Product cards (Price, ★ Rating, Flipkart Assured), Size buttons (`S/M/L/XL`), ADD TO CART / BUY NOW.",
        flow_steps="1) Open `flipkart.com/search?q=...`; 2) Dismiss login popup if present; 3) Compare Top 3 options (Price / Rating / Delivery) with Amazon result if cross-checking -> show chips -> Add chosen item + size -> STOP at Payments step.",
        payment_boundary="Continue / Payment Options -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="myntra.com",
        category="shopping",
        title="Myntra Fashion & Clothes",
        search_url_template="https://www.myntra.com/{slug}",
        selectors_hint="Search bar, Gender/Price/Brand filters, Size buttons (`38/40/M/L`), ADD TO BAG, GO TO BAG, PLACE ORDER.",
        flow_steps="Search item, show Top 3 picks (Brand / Price / Rating) as chips, confirm Size before ADD TO BAG if not specified, go to Bag -> Checkout Address -> STOP at Payment.",
        payment_boundary="CONTINUE TO PAYMENT / PAY NOW -> STOP cleanly for manual Admin payment.",
    ),
    WebPlaybook(
        domain="claude.ai",
        category="productivity",
        title="Claude Web App",
        search_url_template="https://claude.ai/new",
        selectors_hint="ProseMirror `contenteditable` Reply/Message composer at bottom, Send button (`aria-label='Send message'`), Copy response button.",
        flow_steps="Always focus composer via `browser.dom_type` (`submit_after_typing=true`) instead of bare coordinate `click`; wait for streaming response to settle before reading.",
        payment_boundary="N/A",
    ),
)

_BOOKING_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("cab", ("cab", "taxi", "uber", "ola", "rapido", "auto ride")),
    ("train", ("train", "irctc", "confirmtkt", "ixigo", "rail", "tatkal", "pnr", "sleeper", "3a", "2a", "vande bharat")),
    ("cinema", ("movie", "cinema", "bookmyshow", "pvr", "inox", "ticket show", "imax", "theatre", "theater")),
    ("flight", ("flight", "airline", "airport", "makemytrip", "skyscanner", "indigo", "air india", "vistara")),
    ("food", ("order food", "food", "swiggy", "zomato", "pizza", "biryani", "burger", "dinner", "lunch", "breakfast", "restaurant", "eat")),
    ("shopping", ("buy", "order", "shop", "amazon", "flipkart", "myntra", "clothes", "shirt", "shoes", "t-shirt", "jeans", "headphones", "laptop", "phone", "product")),
)


def detect_goal_category(goal: str) -> Optional[str]:
    low = (goal or "").lower()
    for cat, cues in _BOOKING_CATEGORY_KEYWORDS:
        if any(c in low for c in cues):
            return cat
    return None


def build_direct_search_url(site: str, query: str) -> Optional[str]:
    low = (site or "").strip().lower()
    q_enc = urllib.parse.quote_plus((query or "").strip())
    slug = re.sub(r"[^a-z0-9]+", "-", (query or "").strip().lower()).strip("-")
    for pb in WEB_ATLAS:
        if low in pb.domain or pb.domain.split(".")[0] == low or low in pb.title.lower():
            return pb.search_url_template.format(query=q_enc, slug=slug or q_enc)
    return None


def match_atlas_playbooks(goal: str, domain: Optional[str] = None) -> list[WebPlaybook]:
    dom_low = (domain or "").strip().lower()
    if dom_low.startswith("www."):
        dom_low = dom_low[4:]
    hits: list[WebPlaybook] = []
    if dom_low:
        for pb in WEB_ATLAS:
            if pb.domain in dom_low or dom_low in pb.domain:
                hits.append(pb)
                break
    cat = detect_goal_category(goal)
    if cat:
        for pb in WEB_ATLAS:
            if pb.category == cat and pb not in hits:
                hits.append(pb)
    return hits[:3]


def format_atlas_hint(goal: str, domain: Optional[str] = None, max_chars: int = 640) -> str:
    """Return a concise, task-matched web app cheat sheet (empty string when unrelated)."""
    pbs = match_atlas_playbooks(goal, domain)
    if not pbs:
        return ""
    primary = pbs[0]
    alts = ", ".join(p.domain for p in pbs[1:3])
    lines = [
        f"WEB SPECIALIST ({primary.title} — {primary.domain}):",
        f"- Strict Boundary: {primary.payment_boundary}",
        f"- Optimal Workflow: {primary.flow_steps}",
        f"- Key UI Controls: {primary.selectors_hint}",
    ]
    if alts:
        lines.append(f"- Comparison Alternatives: {alts}")
    return "\n".join(lines)[:max_chars]


def build_cross_platform_compare_urls(query: str, category: Optional[str] = None) -> list[tuple[str, str]]:
    """Build targeted multi-platform comparison URLs/queries for background price research."""
    cat = category or detect_goal_category(query) or "shopping"
    clean_q = re.sub(
        r"\b(compare|price|prices|best|cheapest|order|book|buy|please|hey\s+dot|for\s+me)\b",
        " ",
        query,
        flags=re.IGNORECASE,
    )
    clean_q = " ".join(clean_q.split()).strip() or query.strip()
    q_enc = urllib.parse.quote_plus(clean_q)
    if cat == "shopping":
        return [
            ("Amazon India", f"https://www.amazon.in/s?k={q_enc}"),
            ("Flipkart", f"https://www.flipkart.com/search?q={q_enc}"),
        ]
    if cat == "food":
        return [
            ("Swiggy", f"https://www.swiggy.com/search?query={q_enc}"),
            ("Zomato", f"https://www.zomato.com/search?q={q_enc}"),
        ]
    if cat == "flight":
        return [
            ("Google Flights", f"https://www.google.com/travel/flights?q={q_enc}"),
            ("Ixigo Flights", f"https://www.ixigo.com/search/result/flight?q={q_enc}"),
        ]
    if cat == "train":
        return [
            ("ConfirmTkt", "https://www.confirmtkt.com/rbooking-d/"),
            ("Ixigo Trains", "https://www.ixigo.com/trains"),
            ("IRCTC", "https://www.irctc.co.in/nget/train-search"),
        ]
    if cat == "cinema":
        return [
            ("BookMyShow", "https://in.bookmyshow.com/explore/movies"),
        ]
    return []
