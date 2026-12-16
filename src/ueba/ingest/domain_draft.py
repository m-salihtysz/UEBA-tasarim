"""Draft domain categories, assigned from the domain name alone (no answer-key input). Pending user approval."""
import csv

from ueba.common.config import path_of

CATS = {
    "cloud_file_sharing": "mediafire dropbox yousendit 4shared filesonic fileserve megaupload filestube scribd slideshare box.com",
    "image_hosting": "imageshack photobucket yfrog twitpic imgur picnik lockerz shutterfly istockphoto shutterstock flickr",
    "torrent_piracy": "thepiratebay btjunkie demonoid torrentz.eu kat.ph ilivid",
    "leak_site": "wikileaks.org",
    "keylogger_tools": "refog dailykeylogger keylogpc actualkeylogger softactivity spectorsoft webwatchernow best-spy-soft actionalert relytec blackhatworld",
    "job_search": "careerbuilder monster.com indeed simplyhired job-hunt jobhuntersbible taleo elance freelancer fiverr odesk flippa",
    "competitor_defense": "lockheedmartin northropgrumman raytheon boeing harris.com",
    "remote_access": "logmein citrixonline gotomeeting",
    "social_media": "facebook myspace twitter tumblr instagr.am pinterest livejournal tagged fubar meetup linkedin ning cafemom reddit stumbleupon digg icio.us hootsuite klout okcupid match.com eharmony pof.com deviantart networkedblogs justin.tv qq.com sina.com.cn t.co fbcdn twimg gotjumped mylife",
    "webmail_isp": "inbox.com aol.com live.com earthlink rr.com cox.net cox.com comcast charter.net optimum.net centurylink me.com verizon.com att.com",
    "search_portal": "google yahoo bing ask.com baidu mywebsearch searchqu conduit msn.com about.com",
    "advertising_tracking": "outbrain doubleclick linksynergy shareasale clickbank cj.com optmd tribalfusion statcounter mgid megaclick addthis feedburner linkwithin compete.com shopathome fatwallet",
    "business_services": "zendesk salesforce godaddy networksolutions 1and1 hostgator bluehost secureserver mailchimp constantcontact icontact intuit hubspot basecamphq infusionsoft getresponse aweber authorize.net mcssl force.com custhelp surveymonkey eventbrite amazonaws.com wordpress.org sourceforge joomla php.net w3schools stackoverflow",
    "blog_hosting": "wordpress.com blogspot weebly typepad webs.com squidoo hubpages posterous paper.li files.wordpress",
    "video_streaming": "hulu netflix youtube vimeo dailymotion metacafe tudou pandora last.fm soundcloud directv",
    "gaming": "gamespot gamestop ign.com pogo battle.net sparkstudios",
    "banking_finance": "wellsfargo chase.com citibank usbank pnc.com bankofamerica capitalone americanexpress usaa fidelity td.com netteller ingdirect discovercard paypal accountonline citi.com bankrate marketwatch seekingalpha",
    "government": ".gov ca.gov irs.gov nasa.gov noaa.gov weather.gov nih.gov lds.org",
    "travel": "kayak priceline hotwire expedia orbitz travelocity tripadvisor hotels.com jetblue southwest united.com delta.com aa.com hilton marriott",
    "dating_adult": "backpage",
    "shopping": "ebay amazon.com etsy costco walmart target.com macys kohls newegg tigerdirect overstock zappos groupon livingsocial 1saleaday retailmenot coupons swagbucks officedepot staples homedepot lowes ikea bestbuy toysrus bedbath victoriassecret vistaprint buy.com nextag bizrate woot gilt zazzle cafepress nordstrom jcpenney sears kmart qvc shoplocal slickdeals gap.com cvs walgreens bhphoto barnesandnoble dell.com hp.com apple.com adobe.com",
}
KEYS = [(c, w) for c, ws in CATS.items() for w in ws.split()]
SIGNAL = {"cloud_file_sharing", "image_hosting", "torrent_piracy", "leak_site", "keylogger_tools", "job_search",
          "competitor_defense", "remote_access"}
NEWS = ("news", "times", "post", "cnn", "npr", "forbes", "wsj", "tribune", "huffington", "foxnews", "bbc", "reuters",
        "usatoday", "latimes", "politico", "bloomberg", "cnbc", "businessinsider", "slate", "time.com", "drudge",
        "realclear", "newsmax", "theblaze", "guardian", "telegraph", "dailymail", "dailybeast", "examiner", "patch.com",
        "ap.org", "sfgate", "boston.com", "ajc.com", "bizjournals", "businessweek", "indiatimes", "nypost", "wired",
        "gawker", "mashable", "techcrunch", "engadget", "gizmodo", "lifehacker", "cnet", "pcmag", "pcworld", "macrumors")
ENT = ("imdb", "eonline", "tmz", "perezhilton", "mtv", "comedycentral", "buzzfeed", "cracked", "break.com", "thechive",
       "egotastic", "quickmeme", "worldstar", "usmagazine", "ew.com", "hollywoodreporter", "rottentomatoes", "tvguide",
       "zap2it", "aoltv", "sidereel", "fandango", "ticketmaster", "stubhub", "people.com", "mediatakeout", "disney",
       "cbs.com", "nbc.com", "abc.go.com", "go.com", "foodnetwork", "allrecipes", "urbanspoon", "yelp", "goodreads")
SPORTS = ("nfl", "mlb", "nhl", "espn", "cbssports", "nbcsports", "foxsports", "bleacherreport", "rotoworld", "rivals", "scout.com")
REF = ("wikipedia", "wikimedia", "wikia", "wikihow", "answers.com", "reference.com", "m-w.com", "thefreedictionary",
       "howstuffworks", "ehow", "archive.org", "timeanddate", "urbandictionary", "mayoclinic", "webmd", "livestrong",
       "biblegateway", "blackboard", "weather.com", "accuweather", "wunderground", "mapquest", "whitepages",
       "yellowpages", "superpages", "citysearch", "local.com", "manta.com", "merchantcircle", "city-data", "zillow",
       "trulia", "realtor", "redfin", "autotrader", "cars.com", "edmunds", "kbb", "legacy.com", "domaintools", "ancestry")


def _match(domain: str, key: str) -> bool:
    labels = domain.split(".")
    if key.startswith("."):
        return domain.endswith(key)
    if "." in key:
        return domain == key or domain.endswith("." + key) or domain.startswith(key + ".")
    return any(l == key or (len(key) >= 7 and l.startswith(key)) for l in labels[:-1])


def category(domain: str) -> str:
    for cat, key in KEYS:
        if _match(domain, key):
            return cat
    if any(k in domain for k in SPORTS):
        return "sports"
    if any(k in domain for k in NEWS):
        return "news_tech_media"
    if any(k in domain for k in ENT):
        return "entertainment"
    if any(k in domain for k in REF):
        return "reference_local"
    return "general_other"


def run(cfg: dict) -> None:
    import duckdb
    db = duckdb.connect(str(path_of(cfg, "tmp") / "discover.duckdb"), read_only=True)
    allrows = db.execute("SELECT domain, count(*) FROM ev_http GROUP BY 1 ORDER BY 2 DESC").fetchall()
    rep = path_of(cfg, "reports") / "faz0" / "top_domains.csv"
    with open(rep, newline="") as f:
        top = list(csv.DictReader(f))
    for r in top:
        r["category"] = category(r["domain"])
    with open(rep, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(top[0].keys()))
        w.writeheader()
        w.writerows(top)
    out = path_of(cfg, "reports") / "faz0" / "domain_categories_draft.csv"
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["domain", "category", "signal", "visits", "status"])
        for d, n in allrows:
            c = category(d)
            w.writerow([d, c, c in SIGNAL, n, "draft"])
