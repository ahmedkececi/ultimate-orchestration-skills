"""Explain a saved unit choice or preview a choice for new work."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).absolute().parent))

from catalogs import _configure_stdio, safe_output
import read_quota
import resolve_lanes as lanes
import unit
from uos import command_language


REASONS = {
    "expires_soon": ("Equal in quality, and its weekly quota would expire unused soon.",
                     "Kalite eşit ve haftalık kotası yakında kullanılmadan sıfırlanacak."),
    "no_review_capacity": ("No other model family has room for the review now.",
                           "İnceleme için şu an başka bir model ailesinde yer yok."),
    "ready": ("This lane can start.", "Bu hat başlayabilir."),
    "replay": ("This unit already has a reservation.", "Bu iş için zaten kota ayrılmış."),
    "not_authorized": ("The profile does not allow this lane for the role.", "Profil bu rol için bu hatta izin vermiyor."),
    "restricted_data": ("This lane cannot handle restricted data.", "Bu hat kısıtlı veriyi işleyemez."),
    "pool_not_allowed": ("This request does not allow the pool.", "Bu istek havuza izin vermiyor."),
    "pool_closed": ("The pool is closed for delegated work.", "Havuz devredilen işlere kapalı."),
    "credits_off": ("This Claude plan bills the model to usage credits, and you have not allowed that.",
                    "Bu Claude paketinde model kullanım kredisi harcıyor ve buna izin vermedin."),
    "credits_unknown": ("Claude has not yet said whether your plan includes this model.",
                        "Claude, paketinin bu modeli içerip içermediğini henüz bildirmedi."),
    "trial_required": ("This model needs a successful connection trial.", "Bu model için bağlantı denemesi başarılı olmalı."),
    "runner_mismatch": ("The profile and connection name different runners.", "Profil ve bağlantı farklı çalıştırıcılar belirtiyor."),
    "stale": ("The quota reading is out of date.", "Kota ölçümü eski."),
    "quota_unknown": ("The quota reading is incomplete or missing.", "Kota ölçümü eksik veya yok."),
    "projected_overflow": ("This unit would take the pool past its stop limit.", "Bu iş havuzu durdurma sınırının üstüne çıkarır."),
    "projected_deprioritized": ("After this unit, quota use would reach the move limit.", "Bu işten sonra kota kullanımı geçiş sınırına ulaşır."),
    "deprioritized": ("Quota use has reached the move limit.", "Kota kullanımı geçiş sınırına ulaştı."),
    "protected": ("The pool is protected and another lane can do the work.", "Havuz korumalı ve işi başka bir hat yapabilir."),
    "no_score": ("There is no comparable score for this work.", "Bu iş için karşılaştırılabilir puan yok."),
    "advisory_only": ("The profile has no explicit lane permissions.", "Profilde açık hat izinleri yok."),
    "independence_required": ("The review needs a different known model family.", "İnceleme için farklı ve bilinen bir model ailesi gerekiyor."),
    "ambiguous": ("The candidate matches more than one pool.", "Aday birden çok havuzla eşleşiyor."),
    "not_found": ("The resolver could not find this candidate.", "Seçici bu adayı bulamadı."),
    "no_lane": ("The resolver found no lane it could recommend.", "Seçici önerebileceği bir hat bulamadı."),
    "easy_trial": ("An explicit easy trial can start without a score.", "Açıkça seçilen kolay deneme puansız başlayabilir."),
    "easy_floor_off": ("The profile has no minimum score for easy work.", "Profilde kolay işler için en düşük puan yok."),
    "good_enough": ("The score meets the minimum for easy work.", "Puan kolay işler için gereken alt sınırı karşılıyor."),
    "below_easy_floor": ("The score is below the minimum for easy work.", "Puan kolay işler için gereken alt sınırın altında."),
    "pool_down": ("The pool is down.", "Havuz çalışmıyor."),
    "pool_probe_only": ("The pool needs a recovery check.", "Havuzun yeniden çalıştığı doğrulanmalı."),
    "pool_stopped": ("Quota use has reached the stop limit.", "Kota kullanımı durdurma sınırına ulaştı."),
    "pool_budget": ("The pool has too little budget left.", "Havuzun kalan bütçesi yetersiz."),
    "pool_up": ("The pool is up.", "Havuz çalışıyor."),
    "pool_stale": ("The pool has an old quota reading.", "Havuzun kota ölçümü eski."),
    "pool_quota_unknown": ("The pool quota is unknown.", "Havuzun kotası bilinmiyor."),
    "pool_deprioritized": ("The pool has reached the move limit.", "Havuz geçiş sınırına ulaştı."),
    "pool_untracked": ("There is no quota record for the pool.", "Havuz için kota kaydı yok."),
}


def reason(code, lang):
    return REASONS.get(code, (code, code))[lang == "tr"]


def lane_name(row):
    name = f"{row['model']}:{row['effort']}"
    return f"{name} ({row['pool']})" if row.get("pool") else name


def saved(workspace, uid, lang, say):
    units = unit.load_units(safe_output(workspace, unit.LOG))
    if uid is None:
        uid = next((key for key in reversed(units) if "started_at" in units[key]), None)
    if uid is None:
        print(say("No units have been recorded.", "Henüz iş kaydedilmedi."))
        return 1
    item = units.get(uid)
    if not item or "started_at" not in item:
        print(say(f"Unit {uid} was not found. Run uos status.", f"{uid} işi bulunamadı. uos status komutunu çalıştır."))
        return 1
    result = item.get("result") or ("finished" if "finished_at" in item else "open")
    if lang == "tr":
        result = {"finished": "bitti", "open": "açık", "accepted": "kabul edildi",
                  "rejected": "reddedildi", "cancelled": "iptal edildi"}.get(result, result)
    print(f"{uid} ({result}).")
    choice = item.get("choice") or {}
    chosen = choice.get("chosen") or choice.get("selected") or {}
    others = choice.get("alternatives", choice.get("others", []))
    row = {**item["lane"], **chosen}
    for label, option in [(say("Chosen", "Seçilen"), row),
                          *((say("Alternative", "Diğer seçenek"), other) for other in others[:3])]:
        details = []
        if option.get("score") is not None:
            details.append(say(f"score {option['score']}", f"puan {option['score']}"))
        headroom = option.get("headroom", option.get("headroom_pct"))
        if headroom is not None:
            details.append(say(f"headroom {headroom}%", f"kalan kota %{headroom}"))
        print(f"{label} {lane_name(option)}" + (f" · {', '.join(details)}" if details else "") + ".")
        for code in option.get("reason_codes", choice.get("reason_codes", []) if option is row else []):
            print(reason(code, lang))
    if not choice:
        print(say("The reason, score, quota and alternatives were not recorded.",
                  "Seçim nedeni, puan, kota ve diğer seçenekler kaydedilmedi."))
    return 0


def reserved(report, row, now):
    providers = report["providers"]
    account, pool = row.get("account"), row["pool"]
    model = lanes.normalize_state_key(row["model"])
    model = f"{account}/{model}" if account and pool != "codex" else model
    scopes = {account or pool, model} | ({"codex"} if pool == "codex" else set())
    if any(providers.get(scope, {}).get("shared_reasons") for scope in scopes):
        return True
    if not report["state_path"]:
        return None
    state = read_quota.load_state(Path(report["state_path"]))
    pending = lanes.parse_pending(state)
    _, totals = lanes._reconcile_reservations(pending, providers, now)
    return any(any(totals.get(scope, {}).values()) for scope in scopes)


def next_step(decision, codes, say, high_stakes):
    option = decision["selected"] if decision["can_start"] else decision["next_startable"]
    if option:
        name = lane_name(option)
        if high_stakes:
            return say(f"Use {name} and arrange an independent review.", f"{name} hattını kullan ve bağımsız inceleme ayarla.")
        return say(f"Use {name}.", f"{name} hattını kullan.")
    if set(codes) & {"stale", "quota_unknown", "pool_stale", "pool_quota_unknown", "pool_untracked"}:
        return say("Refresh the quota reading and check again.", "Kota ölçümünü yenile ve tekrar denetle.")
    if set(codes) & {"projected_overflow", "projected_deprioritized", "deprioritized", "pool_stopped", "pool_deprioritized"}:
        return say("Wait for quota to reset or try a smaller unit.", "Kotanın sıfırlanmasını bekle veya daha küçük bir iş dene.")
    if "pool_budget" in codes:
        return say("Check the pool's budget.", "Havuzun bütçesini denetle.")
    if "independence_required" in codes:
        return say("Choose a reviewer from a different model family.", "Farklı bir model ailesinden inceleyen seç.")
    if "trial_required" in codes:
        return say("Run the connection trial for this model.", "Bu model için bağlantı denemesini çalıştır.")
    if set(codes) & {"not_found", "ambiguous", "no_score"}:
        return say("Try another candidate for this role.", "Bu rol için başka bir aday dene.")
    return say("Run uos doctor and check the profile and pool settings.",
               "uos doctor komutunu çalıştır, profili ve havuz ayarlarını denetle.")


def preview(workspace, args, lang, say):
    now = datetime.now(timezone.utc)
    report = lanes.resolve_from_paths(workspace=workspace, role=args.role, unit_size=args.unit_size,
                                      candidate=args.candidate, author_family=args.author_family,
                                      high_stakes=args.high_stakes, restricted_data=args.restricted_data, now=now)
    decision = report["decision"]
    selected = decision["selected"]
    rows = report["ranked"] + report["excluded"]
    if selected:
        key = lanes.lane_key(selected["model"], selected["effort"], selected["pool"])
        row = next((item for item in rows if lanes.lane_key(item["model"], item["effort"], item["pool"]) == key), None)
    else:
        row = next((item for item in rows if lanes.PERMISSION_REASONS.isdisjoint(item.get("reasons", ()))), None)
    codes = decision["reason_codes"]
    allowed = False
    fits = read = enough = held = opened = None
    if row:
        print(lane_name(row) + ".")
        strict_review = args.high_stakes and args.role == "review"
        if not selected:
            codes = lanes._reason_codes(row, advisory=report["advisory"], strict_review=strict_review)
        allowed = not report["advisory"] and lanes.PERMISSION_REASONS.isdisjoint(row.get("reasons", ()))
        fits = (row["score"] is not None or "easy_trial" in codes) and (not strict_review or row["cross_family"])
        state = row["pool_state"]
        read = not (row["quota_unknown"] or row["stale"])
        opened = row["pool"] not in report["closed_pools"] and state not in ("down", "probe-only")
        if state in ("stopped", "deprioritized", "budget") or row["projected_overflow"]:
            enough = False
        elif read and (row["projected_headroom_pct"] is not None or "connection" in row):
            enough = not row["projected_deprioritized"]
        held = reserved(report, row, now)
    elif selected:
        print(lane_name(selected) + ".")
    words = {True: say("yes", "evet"), False: say("no", "hayır"), None: say("unknown", "bilinmiyor")}
    for label, value in (
        (say("Allowed", "İzinli"), allowed),
        (say("Fits the work", "İşe uygun"), fits),
        (say("Quota read", "Kota okundu"), read),
        (say("Quota enough after this unit", "Bu işten sonra kota yeterli"), enough),
        (say("Reserved by others", "Başka işler için kota ayrılmış"), held),
        (say("Pool open", "Havuz açık"), opened),
    ):
        print(f"{label}: {words[value]}.")
    for code in codes:
        print(reason(code, lang))
    print(next_step(decision, codes, say, args.high_stakes))
    return 0


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(prog="uos why", description=__doc__)
    parser.add_argument("unit", nargs="?")
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--lang", choices=("en", "tr"))
    parser.add_argument("--role", choices=lanes.ROLES)
    parser.add_argument("--unit-size", choices=lanes.UNIT_SIZES)
    parser.add_argument("--candidate")
    parser.add_argument("--high-stakes", action="store_true")
    parser.add_argument("--restricted-data", action="store_true")
    parser.add_argument("--author-family", help="Author's model family for a high-stakes review.")
    args = parser.parse_args(argv)
    lang = command_language(args.lang)

    def say(en, tr):
        return tr if lang == "tr" else en

    try:
        if any((args.role, args.unit_size, args.candidate, args.high_stakes, args.restricted_data, args.author_family)):
            if not (args.role and args.unit_size) or args.unit:
                print(say("For a preview, use --role and --unit-size without a unit name.",
                          "Önizleme için iş adı vermeden --role ve --unit-size kullan."), file=sys.stderr)
                return 1
            if args.high_stakes and args.role == "review" and not args.author_family:
                print(say("For a high-stakes review, add --author-family.",
                          "Yüksek riskli inceleme için --author-family ekle."), file=sys.stderr)
                return 1
            return preview(args.workspace.resolve(), args, lang, say)
        return saved(args.workspace.resolve(), args.unit, lang, say)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError, read_quota.QuotaError):
        print(say("Could not read the choice. Run uos doctor.",
                  "Seçim okunamadı. uos doctor komutunu çalıştır."), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
