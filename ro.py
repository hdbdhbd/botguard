import json
import os
import random
import signal
import string
import time
from datetime import datetime
import requests

VALIDATE_URL = "https://auth.roblox.com/v1/usernames/validate"
LOOKUP_URL = "https://users.roblox.com/v1/usernames/users"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.roblox.com/",
    "Origin": "https://www.roblox.com",
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
}

ALL_LETTERS = string.ascii_lowercase
RARE_LETTERS = "qxzjvkymw"
DIGITS = string.digits
STOP_REQUESTED = False
DELAY = 1.2


def handle_sigint(signum, frame):
    global STOP_REQUESTED
    if STOP_REQUESTED:
        print("\n[!] Force exit.")
        os._exit(1)
    STOP_REQUESTED = True
    print("\n\n[!] Stopping safely... (Ctrl+C again to force quit)")


signal.signal(signal.SIGINT, handle_sigint)


def load_lines(filename):
    try:
        with open(filename, "r", encoding="utf-8") as f:
            return {line.strip().lower() for line in f if line.strip()}
    except FileNotFoundError:
        return set()


def append_line(filename, text):
    with open(filename, "a", encoding="utf-8") as f:
        f.write(text + "\n")


def sleep_interruptible(seconds):
    end = time.time() + seconds
    while time.time() < end and not STOP_REQUESTED:
        time.sleep(0.2)


def generate_smart_usernames(base_letter, length, count, already_seen):
    raw_base = (base_letter or "").strip().lower()
    use_any_start = raw_base in ("*", "all", "rand", "random")
    start_char = raw_base[:1] if (raw_base and raw_base[:1] in ALL_LETTERS) else "m"

    results = []
    batch_seen = set()
    max_tries = max(count * 120, 500)
    tries = 0
    rc = random.choice

    while len(results) < count and tries < max_tries and not STOP_REQUESTED:
        tries += 1
        c = rc(ALL_LETTERS) if use_any_start else start_char

        if length == 5:
            pattern = random.randint(1, 4)
            if pattern == 1:
                u = f"{c}{rc(DIGITS)}{rc(RARE_LETTERS)}{rc(DIGITS)}{rc(ALL_LETTERS)}"
            elif pattern == 2:
                u = f"{c}{rc(ALL_LETTERS)}{rc(RARE_LETTERS)}{rc(DIGITS)}{rc(DIGITS)}"
            elif pattern == 3:
                u = f"{c}{rc(DIGITS)}{rc(DIGITS)}{rc(RARE_LETTERS)}{rc(DIGITS)}"
            else:
                u = f"{c}{rc(RARE_LETTERS)}{rc(ALL_LETTERS)}{rc(DIGITS)}{rc(DIGITS)}"
        else:
            pattern = random.randint(1, 6)
            if pattern == 1:
                u = f"{c}{rc(DIGITS)}{rc(RARE_LETTERS)}{rc(DIGITS)}"
            elif pattern == 2:
                u = f"{c}{rc(RARE_LETTERS)}{rc(DIGITS)}{rc(DIGITS)}"
            elif pattern == 3:
                u = f"{c}{rc(DIGITS)}{rc(DIGITS)}{rc(RARE_LETTERS)}"
            elif pattern == 4:
                u = f"{c}{rc(ALL_LETTERS)}{rc(RARE_LETTERS)}{rc(DIGITS)}"
            elif pattern == 5:
                u = f"{c}{rc(DIGITS)}{rc(ALL_LETTERS)}{rc(RARE_LETTERS)}"
            else:
                u = f"{c}{rc(DIGITS)}{rc(RARE_LETTERS)}{rc(ALL_LETTERS)}"

        u = u.lower()
        if len(u) == length and u.isalnum() and u not in already_seen and u not in batch_seen:
            batch_seen.add(u)
            results.append(u)

    return results


def lookup_taken_batch(session, usernames):
    global DELAY
    backoff = 3
    for attempt in range(4):
        if STOP_REQUESTED:
            return "stopped", set()
        try:
            payload = {"usernames": usernames, "excludeBannedUsers": False}
            res = session.post(LOOKUP_URL, json=payload, headers=HEADERS, timeout=10)

            if res.status_code == 429:
                retry_after = res.headers.get("Retry-After")
                wait_time = int(retry_after) if (retry_after and retry_after.isdigit()) else backoff
                wait_time = max(2, min(wait_time, 60))
                print(f"\n[!] 429 lookup -> wait {wait_time}s ({attempt + 1}/4)")
                sleep_interruptible(wait_time)
                backoff = min(backoff * 2, 60)
                DELAY = min(DELAY * 1.5, 8)
                continue

            if res.status_code == 200:
                data = res.json()
                found = set()
                for item in data.get("data", []):
                    name = (item.get("requestedUsername") or item.get("name") or "").lower()
                    if name:
                        found.add(name)
                return "ok", found

            return f"http_{res.status_code}", set()

        except (requests.RequestException, ValueError) as exc:
            print(f"\n[!] Network ({type(exc).__name__}) -> retry in {backoff}s")
            sleep_interruptible(backoff)
            backoff = min(backoff * 2, 60)

    return "failed", set()


def check_single_validation(session, username, birthday="2000-01-01"):
    global DELAY
    if STOP_REQUESTED:
        return None, "stopped"
    params = {"Username": username, "Birthday": birthday}
    backoff = 3
    for attempt in range(3):
        try:
            res = session.get(VALIDATE_URL, params=params, headers=HEADERS, timeout=8)
            if res.status_code == 429:
                DELAY = min(DELAY * 1.5, 8)
                sleep_interruptible(backoff)
                backoff = min(backoff * 2, 30)
                continue
            if res.status_code == 200:
                data = res.json()
                DELAY = max(1.0, DELAY * 0.97)
                return data.get("code"), data.get("message", "")
            return None, f"http_{res.status_code}"
        except (requests.RequestException, ValueError):
            sleep_interruptible(backoff)
            backoff = min(backoff * 2, 30)
    return None, "unresolved"


def log_result(u, status_label):
    append_line("RO_results.jsonl", json.dumps({
        "time": datetime.now().isoformat(timespec="seconds"),
        "username": u,
        "status": status_label,
    }, ensure_ascii=False))


def main():
    print("=== Roblox Smart Username Checker (v5) ===\n")
    base_input = input("[?] Base letter (or '*' for any) [default: m]: ").strip() or "m"
    len_raw = input("[?] Username length (4 or 5) [default: 4]: ").strip()
    char_len = 5 if len_raw == "5" else 4

    count_raw = input("[?] How many to scan? [default: 100]: ").strip()
    target_count = max(1, min(int(count_raw), 1000)) if count_raw.isdigit() else 100

    checked_set = load_lines("RO_checked.txt")
    available_set = load_lines("RO_available.txt")
    known_seen = checked_set | available_set

    candidates = generate_smart_usernames(base_input, char_len, target_count, known_seen)
    if not candidates:
        print("[!] No new candidates left. Try '*' or another letter.")
        return

    with open("RO", "w", encoding="utf-8") as f:
        f.write("\n".join(candidates) + "\n")

    print(f"[+] Generated {len(candidates)} ({char_len}-char) usernames. Scanning...\n")

    session = requests.Session()
    hits = taken = blocked = other = unresolved = 0
    scanned = 0
    batch_size = 50
    total = len(candidates)

    def show(u, label):
        # سطر قصير يناسب شاشة الجوال، ويمسح السطر القديم
        print(
            f"\r\033[K[{scanned}/{total}] H:{hits} T:{taken} B:{blocked} O:{other} U:{unresolved} {u}",
            end="",
            flush=True,
        )

    for i in range(0, total, batch_size):
        if STOP_REQUESTED:
            break

        chunk = candidates[i : i + batch_size]

        status, taken_names = lookup_taken_batch(session, chunk)
        if status == "stopped":
            break
        if status != "ok":
            print(f"\n[!] Batch lookup failed ({status}). Cooling down 20s...")
            sleep_interruptible(20)
            status, taken_names = lookup_taken_batch(session, chunk)
            if status != "ok":
                print("\n[!] Skipping batch (not recorded, will be retried later).")
                unresolved += len(chunk)
                scanned += len(chunk)
                continue

        for u in chunk:
            if STOP_REQUESTED:
                break
            scanned += 1

            if u in taken_names:
                taken += 1
                append_line("RO_checked.txt", u)
                known_seen.add(u)
                log_result(u, "taken")
                show(u, "taken")
                continue

            code, msg = check_single_validation(session, u)

            if code is None:
                unresolved += 1
                log_result(u, f"unresolved:{msg}")
                show(u, f"unresolved:{msg}")
                sleep_interruptible(DELAY)
                continue

            append_line("RO_checked.txt", u)
            known_seen.add(u)

            if code == 0:
                hits += 1
                if u not in available_set:
                    append_line("RO_available.txt", u)
                    available_set.add(u)
                label = "valid_code_0"
                print(f"\r\033[K[ AVAILABLE!! ] -> {u}")
            elif code == 1:
                taken += 1
                label = "taken"
            elif code == 2:
                blocked += 1
                label = "inappropriate"
            else:
                other += 1
                label = msg or f"code={code}"

            log_result(u, label)
            show(u, label)
            sleep_interruptible(DELAY + random.uniform(0, 0.5))

        if i + batch_size < total and not STOP_REQUESTED:
            sleep_interruptible(random.uniform(1.2, 2.0))

    print(
        f"\n\n[+] Done! Hits: {hits} | Taken: {taken} | Blocked: {blocked} | "
        f"Other: {other} | Unresolved: {unresolved}\nFile: RO_available.txt"
    )


if __name__ == "__main__":
    main()
