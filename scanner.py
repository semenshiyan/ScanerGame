import os
import json
from datetime import datetime, timezone
from curl_cffi import requests

TG_TOKEN = os.environ["TG_TOKEN"]
TG_CHAT_ID = os.environ["TG_CHAT_ID"]
SENT_FILE = "sent_matches.json"

def send_telegram(text):
    url = f"https://telegram.org{TG_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True})

def frac_to_dec(frac_str):
    if not frac_str or "/" not in frac_str:
        return 0.0
    num, den = map(int, frac_str.split("/"))
    return round(1 + (num / den), 2)

def load_sent():
    if os.path.exists(SENT_FILE):
        with open(SENT_FILE, "r") as f:
            return set(json.load(f))
    return set()

def save_sent(sent_set):
    with open(SENT_FILE, "w") as f:
        json.dump(list(sent_set), f)

def fetch_json(url):
    resp = requests.get(url, impersonate="chrome120", timeout=15)
    return resp.json() if resp.status_code == 200 else {}

def main():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    events_data = fetch_json(f"https://sofascore.com{today}")
    events = events_data.get("events", [])
    sent_matches = load_sent()
    now_ts = datetime.now(timezone.utc).timestamp()

    for ev in events:
        if ev.get("status", {}).get("type") != "notstarted":
            continue
        
        match_id = str(ev["id"])
        if match_id in sent_matches:
            continue

        start_ts = ev.get("startTimestamp", 0)
        mins_to_start = (start_ts - now_ts) / 60
        if mins_to_start < 0 or mins_to_start > 720:  # Берем матчи в ближайшие 12 часов
            continue

        # 1. Проверяем коэффициенты (открытие и текущие)
        odds_data = fetch_json(f"https://sofascore.com{match_id}/odds/1/all")
        markets = odds_data.get("markets", [])
        full_time = next((m for m in markets if m.get("marketName") == "Full time"), None)
        if not full_time:
            continue

        choices = {c["name"]: c for c in full_time.get("choices", [])}
        if not all(k in choices for k in ("1", "2")):
            continue

        init_1 = frac_to_dec(choices["1"].get("initialFractionalValue"))
        curr_1 = frac_to_dec(choices["1"].get("fractionalValue"))
        init_2 = frac_to_dec(choices["2"].get("initialFractionalValue"))
        curr_2 = frac_to_dec(choices["2"].get("fractionalValue"))

        if not all([init_1, curr_1, init_2, curr_2]):
            continue

        reasons = []

        # Условие А: П1 был фаворитом (< 1.85), но кэф на П2 упал минимум на 18%
        if init_1 < 1.85 and curr_2 <= init_2 * 0.82:
            drop_pct = round((1 - curr_2 / init_2) * 100, 1)
            reasons.append(f"📉 Прогруз на П2 (-{drop_pct}%): {init_2} → {curr_2} (П1 вырос {init_1} → {curr_1})")

        # Условие Б: П2 был фаворитом (< 1.85), но кэф на П1 упал минимум на 18%
        if init_2 < 1.85 and curr_1 <= init_1 * 0.82:
            drop_pct = round((1 - curr_1 / init_1) * 100, 1)
            reasons.append(f"📉 Прогруз на П1 (-{drop_pct}%): {init_1} → {curr_1} (П2 вырос {init_2} → {curr_2})")

        # 2. За 65 минут до матча проверяем стартовые составы (если доступны)
        if mins_to_start <= 65:
            lineups = fetch_json(f"https://sofascore.com{match_id}/lineups")
            if lineups.get("confirmed"):
                def avg_rating(side):
                    players = lineups.get(side, {}).get("players", [])[:11]
                    ratings = [p.get("player", {}).get("proposedMarketValueRaw", {}).get("value", 0) for p in players]
                    return sum(ratings) / len(ratings) if ratings else 0

                val_home = avg_rating("home")
                val_away = avg_rating("away")

                # Если П1 фаворит (< 1.80), а стоимость его старта ниже, чем у П2
                if curr_1 < 1.80 and val_home > 0 and val_away > 0 and val_home < val_away * 0.85:
                    reasons.append(f"⚠️ У фаворита (П1, кэф {curr_1}) вышел слабый/резервный состав по стоимости игроков!")
                if curr_2 < 1.80 and val_home > 0 and val_away > 0 and val_away < val_home * 0.85:
                    reasons.append(f"⚠️ У фаворита (П2, кэф {curr_2}) вышел слабый/резервный состав по стоимости игроков!")

        if reasons:
            home_name = ev["homeTeam"]["name"]
            away_name = ev["awayTeam"]["name"]
            tournament = ev["tournament"]["name"]
            slug = ev.get("slug", "match")
            link = f"https://sofascore.com{slug}/{ev.get('customId')}#id:{match_id}"

            msg = (
                f"🚨 <b>Аномалия в линии / составе</b>\n"
                f"🏆 {tournament}\n"
                f"⚽️ <b>{home_name} — {away_name}</b> (старт через {int(mins_to_start)} мин.)\n\n"
                + "\n".join(reasons)
                + f"\n\n🔗 <a href='{link}'>Открыть на Sofascore</a>"
            )
            send_telegram(msg)
            sent_matches.add(match_id)

    save_sent(sent_matches)

if __name__ == "__main__":
    main()
