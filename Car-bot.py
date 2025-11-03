import os
import time
import random
import threading
from datetime import datetime
import sqlite3
import re
import requests
from bs4 import BeautifulSoup
import telegram
from telegram.ext import Updater, CommandHandler, MessageHandler, Filters

# تنظیمات (از Environment Variables)
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "300"))  # 5 دقیقه
MIN_DISCOUNT = float(os.getenv("MIN_DISCOUNT", "0.16"))

# فیلترهای کاربر
USER_FILTERS = {
    "cities": ["تهران", "کرج", "مشهد"],
    "max_km": 200_000,
    "min_year": 1395,
    "colors": [],
    "models": []
}

# دیتابیس
DB_NAME = "seen_ads.db"
conn = sqlite3.connect(DB_NAME, check_same_thread=False)
cursor = conn.cursor()
cursor.execute('''
CREATE TABLE IF NOT EXISTS seen_ads (
    link TEXT PRIMARY KEY,
    title TEXT,
    price INTEGER,
    timestamp DATETIME
)
''')
cursor.execute('CREATE INDEX IF NOT EXISTS idx_link ON seen_ads(link)')
conn.commit()

# ربات
bot = telegram.Bot(token=TELEGRAM_TOKEN)
updater = Updater(token=TELEGRAM_TOKEN, use_context=True)
dispatcher = updater.dispatcher

# پروکسی (ساده)
PROXIES = []

def load_proxies():
    global PROXIES
    try:
        r = requests.get("https://api.proxyscrape.com/v2/?request=getproxies&protocol=http&timeout=10000&country=all&ssl=all&anonymity=all")
        PROXIES = ["http://" + p.strip() for p in r.text.splitlines() if p.strip()]
    except:
        PROXIES = []

def get_proxy():
    return {"http": random.choice(PROXIES)} if PROXIES else None

def extract_price(text):
    if not text or 'توافقی' in text or 'معاوضه' in text:
        return None
    nums = re.findall(r'\d+', text.replace(',', '').replace('٬', ''))
    if not nums:
        return None
    price = int(''.join(nums))
    if any(x in text for x in ['میلیون', 'ميليون']):
        price *= 1_000_000
    elif 'میلیارد' in text:
        price *= 1_000_000_000
    return price

def scrape_divar():
    url = "https://divar.ir/s/iran/car"
    headers = {"User-Agent": random.choice([
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    ])}
    try:
        proxy = get_proxy()
        response = requests.get(url, headers=headers, proxies=proxy, timeout=15)
        soup = BeautifulSoup(response.text, 'html.parser')
        items = soup.select('.post-card-item')  # ممکنه کلاس تغییر کنه
        results = []
        for item in items[:10]:
            link_tag = item.find('a')
            if not link_tag: continue
            link = "https://divar.ir" + link_tag['href']
            title = item.find('h2')
            price_tag = item.find(class_='kt-post-card__description')
            img_tag = item.find('img')
            if not title or not price_tag: continue

            title_text = title.get_text(strip=True)
            price = extract_price(price_tag.get_text(strip=True))
            image = img_tag.get('src') if img_tag else None

            if price and is_wanted_car(title_text):
                results.append({
                    "title": title_text,
                    "price": price,
                    "link": link,
                    "image": image,
                    "source": "دیوار"
                })
        return results
    except Exception as e:
        print(f"خطا دیوار: {e}")
        return []

def scrape_sheypoor():
    url = "https://www.sheypoor.com/s/iran/car"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        proxy = get_proxy()
        response = requests.get(url, headers=headers, proxies=proxy, timeout=15)
        soup = BeautifulSoup(response.text, 'html.parser')
        items = soup.select('article.item')
        results = []
        for item in items[:10]:
            link_tag = item.find('a')
            if not link_tag: continue
            link = "https://www.sheypoor.com" + link_tag['href']
            title = item.find('h2')
            price_tag = item.find('p', class_='price')
            img_tag = item.find('img')
            if not title or not price_tag: continue

            title_text = title.get_text(strip=True)
            price = extract_price(price_tag.get_text(strip=True))
            image = img_tag.get('src') if img_tag else None

            if price and is_wanted_car(title_text):
                results.append({
                    "title": title_text,
                    "price": price,
                    "link": link,
                    "image": image,
                    "source": "شیپور"
                })
        return results
    except Exception as e:
        print(f"خطا شیپور: {e}")
        return []

def is_wanted_car(title):
    title_lower = title.lower()
    if USER_FILTERS["cities"] and not any(city.lower() in title_lower for city in USER_FILTERS["cities"]):
        return False
    year_match = re.search(r'1[34]\d{2}', title)
    if year_match and int(year_match.group()) < USER_FILTERS["min_year"]:
        return False
    return True

AVERAGE_PRICES = {
    "پژو 206": 350_000_000,
    "پراید": 200_000_000,
    "سمند": 400_000_000,
    # مدل‌های مورد علاقه‌ت رو اضافه کن
}

def update_average_prices():
    global AVERAGE_PRICES
    print("قیمت‌ها آپدیت شد (دمو - بعداً از bama اسکرپ کن)")

def is_cheap(car):
    title = car['title'].lower()
    price = car['price']
    for model, avg in AVERAGE_PRICES.items():
        if model in title:
            if (avg - price) / avg >= MIN_DISCOUNT:
                return avg
    return None

def send_alert(car, avg_price):
    discount = (avg_price - car['price']) / avg_price
    msg = (
        f"*آگهی ارزان پیدا شد!*\n\n"
        f"**{car['title']}**\n"
        f"💰 قیمت: `{car['price']:,}` تومان\n"
        f"📊 میانگین: `{avg_price:,}` تومان\n"
        f"📉 تخفیف: `{discount:.1%}`\n"
        f"🔗 [{car['source']}]({car['link']})\n"
        f"⏰ {datetime.now().strftime('%H:%M')}"
    )
    try:
        if car['image']:
            bot.send_photo(chat_id=CHAT_ID, photo=car['image'], caption=msg, parse_mode='Markdown')
        else:
            bot.send_message(chat_id=CHAT_ID, text=msg, parse_mode='Markdown', disable_web_page_preview=True)
    except Exception as e:
        print(f"خطا ارسال: {e}")

def is_seen(link):
    cursor.execute("SELECT 1 FROM seen_ads WHERE link = ?", (link,))
    return cursor.fetchone() is not None

def mark_seen(car):
    cursor.execute(
        "INSERT OR REPLACE INTO seen_ads (link, title, price, timestamp) VALUES (?, ?, ?, ?)",
        (car['link'], car['title'], car['price'], datetime.now())
    )
    conn.commit()

def main_loop():
    load_proxies()
    update_average_prices()
    while True:
        try:
            print(f"[{datetime.now().strftime('%H:%M')}] چک کردن...")
            cars = scrape_divar() + scrape_sheypoor()
            for car in cars:
                if is_seen(car['link']):
                    continue
                avg = is_cheap(car)
                if avg:
                    send_alert(car, avg)
                    mark_seen(car)
                    time.sleep(3)
            time.sleep(CHECK_INTERVAL + random.randint(30, 90))
        except Exception as e:
            print(f"خطا: {e}")
            time.sleep(60)

# دستورات تلگرام
def start(update, context):
    update.message.reply_text("ربات فعال شد! 🚗 هر ۵ دقیقه چک می‌کنه.")

dispatcher.add_handler(CommandHandler('start', start))

if __name__ == "__main__":
    threading.Thread(target=main_loop, daemon=True).start()
    updater.start_polling()
    updater.idle()
