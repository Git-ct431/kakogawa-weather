from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import json
import time
import requests

# 座標（JR加古川駅周辺・小数点以下2桁）
LATITUDE = 34.77
LONGITUDE = 134.84
JST = timezone(timedelta(hours=9))

# 曜日の漢字変換用リスト（日付結合時の区切り用に先頭に全角空白を付与）
WEEKDAYS_JP = [
    "\u3000月",
    "\u3000火",
    "\u3000水",
    "\u3000木",
    "\u3000金",
    "\u3000土",
    "\u3000日",
]

# --- 天気コードと日本語名称のマッピング ---
WEATHER_CODE_NAMES = {
    0: "--  晴れ", 1: "--  晴れ", 2: "--  曇り", 3: "--  曇り", 45: "--  霧", 48: "--  霧 凍結",
    51: "L1  霧雨", 53: "L2  霧雨", 55: "L3  霧雨", 56: "L1  霧雨 凍結", 57: "L2  霧雨 凍結", 61: "L1  雨",
    63: "L2  雨", 65: "L3  雨", 66: "L1  雨 凍結", 67: "L2  雨 凍結", 71: "L1  雪", 73: "L2  雪",
    75: "L3  雪", 77: "L1  雪", 80: "L1  雨 時々", 81: "L2  雨 時々", 82: "L3  雨 時々", 85: "L1  雪 時々",
    86: "L2  雪 時々", 95: "L1  雷", 96: "L2  雷 雹", 99: "L3  雷 雹",
}

# 日本語変換マッピング定義
DATA_TYPE_NAMES = {
    "VPWW55": "大雨警報・注意報", "VPWW56": "土砂災害警報・注意報",
    "VPWW57": "高潮警報・注意報", "VPWW58": "暴風雪警報・注意報",
    "VPWW59": "波浪警報・注意報", "VPWW60": "大雪警報・注意報",
    "VPWW61": "その他の注意報", "VPFD61": "早期注意情報",
    "VPWP50": "警戒・注意事項時系列", "VPWS50": "警戒・注意事項集約定時通報",
    "VXKOii": "指定河川洪水予報(氾濫警報・注意報)"
}

WARNING_CODE_NAMES = {
    "00": "解除", "02": "暴風雪警報", "03": "大雨警報", "04": "洪水警報",
    "05": "暴風警報", "06": "大雪警報", "07": "波浪警報", "08": "高潮警報",
    "09": "土砂災害警報", "10": "大雨注意報", "12": "大雪注意報",
    "13": "風雪注意報", "14": "雷注意報", "15": "強風注意報", "16": "波浪注意報",
    "17": "融雪注意報", "18": "洪水注意報", "19": "高潮注意報", "20": "濃霧注意報",
    "21": "乾燥注意報", "22": "なだれ注意報", "23": "低温注意報", "24": "霜注意報",
    "25": "着氷注意報", "26": "着雪注意報", "27": "そのほかの注意報", "29": "土砂災害注意報",
    "32": "暴風雪特別警報", "33": "大雨特別警報", "35": "暴風特別警報",
    "36": "大雪特別警報", "37": "波浪特別警報", "38": "高潮特別警報",
    "39": "土砂災害特別警報", "43": "大雨危険警報",
    "48": "高潮危険警報", "49": "土砂災害危険警報"
}

WARNING_CODE_LEVELS = {
    "00": 0, "10": 2, "14": 2, "18": 2, "19": 2, "29": 2,
    "02": 3, "03": 3, "04": 3, "05": 3, "06": 3, "07": 3, "08": 3, "09": 3,
    "43": 4, "48": 4, "49": 4,
    "32": 5, "33": 5, "35": 5, "36": 5, "37": 5, "38": 5, "39": 5
}


def get_warning_level(w_code):
    """Returns the alert level for a given warning code."""
    if not w_code:
        return None
    return WARNING_CODE_LEVELS.get(w_code, 1)


def calc_pressure_diff_int(pressure_history):
    """
    直近の気圧履歴から整数丸めの気圧変化量（hPa）を返す。
    3点以上ある場合は3時間差分（P_t - P_t-2）、2点の場合は1時間差分。
    """
    if len(pressure_history) >= 3:
        diff = pressure_history[-1] - pressure_history[-3]
    elif len(pressure_history) == 2:
        diff = pressure_history[-1] - pressure_history[-2]
    else:
        return 0
    return round(diff)


def format_pressure_change(diff_int):
    """整数変化量を「+2」「-3」「±0」形式の文字列に変換する。"""
    if diff_int == 0:
        return "±0"
    return f"{diff_int:+d}"


def parse_datetime_fields(time_str):
    """Parses a time string into structured date fields."""
    try:
        if time_str.endswith('Z'):
            dt = datetime.fromisoformat(time_str[:-1] + '+00:00')
        else:
            dt = datetime.fromisoformat(time_str)

        if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
            dt = dt.replace(tzinfo=JST)
        else:
            dt = dt.astimezone(JST)

        return {
            "時刻": time_str,
            "年": dt.year,
            "月": f"{dt.month:02d}",
            "日": f"{dt.day:02d}",
            "曜日": WEEKDAYS_JP[dt.weekday()],
            "時": f"{dt.hour:02d}"
        }
    except Exception:
        return {
            "時刻": time_str,
            "年": 0,
            "月": "00",
            "日": "00",
            "曜日": "",
            "時": "00"
        }


# 気象庁データ専用のパーサークラス
class JMAHyogoParser:
    """Parses JMA raw warning data."""
    def __init__(self, raw_data):
        self.raw_data = raw_data if isinstance(raw_data, list) else []

    def get_prefecture_headers(self):
        headers = []
        for entry in self.raw_data:
            dt_code = entry.get("dataTypeCode")
            headers.append({
                "制御日時": entry.get("controlDatetime"),
                "発表日時": entry.get("reportDatetime"),
                "情報種別": entry.get("infoType"),
                "発表官署": entry.get("publishingOffice"),
                "見出しテキスト": entry.get("headlineText"),
                "データ型コード": dt_code,
                "データ型名称": DATA_TYPE_NAMES.get(dt_code, "不明な情報")
            })
        return headers

    def get_warnings_by_area(self, target_area_code):
        results = []
        for entry in self.raw_data:
            dt_code = entry.get("dataTypeCode")
            dt_code_jp = DATA_TYPE_NAMES.get(dt_code, "不明な情報")

            warning_data = entry.get("warning", {})
            if not isinstance(warning_data, dict):
                continue

            for items in warning_data.values():
                if not isinstance(items, list):
                    continue

                for item in items:
                    if item.get("areaCode") != target_area_code:
                        continue

                    for k in item.get("kinds", []):
                        status = k.get("status")
                        if status in ("継続", "発表"):
                            w_code = k.get("code")
                            results.append({
                                "データ型コード": dt_code,
                                "データ型名称": dt_code_jp,
                                "エリアコード": item.get("areaCode"),
                                "コード": w_code,
                                "警報注意報名": WARNING_CODE_NAMES.get(w_code, "不明なコード"),
                                "警報レベル": get_warning_level(w_code),
                                "ステータス": status,
                                "付加情報": k.get("additions", [])
                            })
        return results


def fetch_hourly(lat, lon):
    """Fetches and processes hourly weather data, excluding past data."""
    try:
        url = (
            f"https://api.open-meteo.com/v1/jma?latitude={lat}&longitude={lon}"
            "&hourly=temperature_2m,precipitation,wind_speed_10m,pressure_msl,weather_code,precipitation_probability"
            "&wind_speed_unit=ms&timezone=Asia%2FTokyo"
            "&past_days=1"
            "&forecast_days=3"
        )
        res = requests.get(url, timeout=15)
        res.raise_for_status()

        res_json = res.json()
        mesh_lat = res_json.get("latitude")
        mesh_lon = res_json.get("longitude")
        elevation = res_json.get("elevation")

        # 観測メッシュ範囲の計算
        my_mesh_location = {
            "requested_latitude": lat,
            "requested_longitude": lon,
            "mesh_latitude": mesh_lat,
            "mesh_longitude": mesh_lon,
            "elevation": elevation,
            "bounds": {
                "south": round(mesh_lat - 0.025, 5) if mesh_lat is not None else None,
                "north": round(mesh_lat + 0.025, 5) if mesh_lat is not None else None,
                "west": round(mesh_lon - 0.03125, 5) if mesh_lon is not None else None,
                "east": round(mesh_lon + 0.03125, 5) if mesh_lon is not None else None,
            }
        }

        hourly_raw = res_json.get("hourly", {})
        times = hourly_raw.get("time", [])
        temps = hourly_raw.get("temperature_2m", [])
        precips = hourly_raw.get("precipitation", [])
        winds = hourly_raw.get("wind_speed_10m", [])
        pressures = hourly_raw.get("pressure_msl", [])
        weather_codes = hourly_raw.get("weather_code", [])
        pop_list = hourly_raw.get("precipitation_probability", [])

        today_str = datetime.now(JST).strftime("%Y-%m-%d")

        # Filter data: Only include current and future periods
        base_1h_list = []
        for i, t in enumerate(times):
            try:
                dt = datetime.fromisoformat(t.replace("Z", ""))
                date_part = dt.strftime("%Y-%m-%d")
            except ValueError:
                continue

            if date_part < today_str:
                continue

            base_1h_list.append({
                "time_1h": t,
                "temperature_1h": temps[i] if i < len(temps) and temps[i] is not None else 0.0,
                "precipitation_1h": precips[i] if i < len(precips) and precips[i] is not None else 0.0,
                "wind_speed_1h": winds[i] if i < len(winds) and winds[i] is not None else 0.0,
                "pressure_1h": pressures[i] if i < len(pressures) and pressures[i] is not None else 0.0,
                "precipitation_probability_1h": pop_list[i] if i < len(pop_list) and pop_list[i] is not None else 0,
                "weather_code_1h": weather_codes[i] if i < len(weather_codes) and weather_codes[i] is not None else 0,
            })

        # 1時間あたりの気象数値を独自変数に入れる
        my_weather_1h = []
        for i, item in enumerate(base_1h_list):
            start_hist = max(0, i - 2)
            pressure_history = [base_1h_list[k]["pressure_1h"] for k in range(start_hist, i + 1)]
            pressure_diff_int = calc_pressure_diff_int(pressure_history)
            pressure_change_str = format_pressure_change(pressure_diff_int)

            w_code = item["weather_code_1h"]
            time_str = item["time_1h"]
            dt_fields = parse_datetime_fields(time_str)

            day_with_weekday = f"{dt_fields['日']}{dt_fields['曜日']}"
            is_midnight = (dt_fields["時"] == "00")

            my_weather_1h.append({
                "時刻": dt_fields["時刻"],
                "年": dt_fields["年"],
                "詳細": {
                    "月": dt_fields["月"] if is_midnight else "",
                    "日": day_with_weekday,
                    "時": dt_fields["時"],
                    "天候": WEATHER_CODE_NAMES.get(w_code, "不明な天気コード"),
                    "降水量": round(item["precipitation_1h"]),
                    "気温": round(item["temperature_1h"]),
                    "風速": round(item["wind_speed_1h"]),
                    "気圧変化": pressure_change_str,
                }
            })

        # 3時間あたりの気象数値を独自変数に入れる
        my_weather_3h = []
        for start_idx in range(0, len(my_weather_1h), 3):
            chunk = my_weather_1h[start_idx : start_idx + 3]
            if not chunk:
                break

            avg_temp = sum(c["詳細"]["気温"] for c in chunk) / len(chunk)
            max_precip = max(c["詳細"]["降水量"] for c in chunk)
            max_wind = max(c["詳細"]["風速"] for c in chunk)

            pressure_diffs = []
            for idx in range(start_idx, min(start_idx + 3, len(base_1h_list))):
                start_hist = max(0, idx - 2)
                hist = [base_1h_list[k]["pressure_1h"] for k in range(start_hist, idx + 1)]
                pressure_diffs.append(calc_pressure_diff_int(hist))

            max_abs_diff = max(pressure_diffs, key=lambda v: abs(v)) if pressure_diffs else 0
            max_pressure_change_display = format_pressure_change(max_abs_diff)

            rep_weather_code = chunk[0]["詳細"]["天候"]

            time_str = base_1h_list[start_idx]["time_1h"]
            dt_fields = parse_datetime_fields(time_str)

            day_with_weekday = f"{dt_fields['日']}{dt_fields['曜日']}"
            is_midnight_3h = (dt_fields["時"] == "00")

            my_weather_3h.append({
                "時刻": dt_fields["時刻"],
                "年": dt_fields["年"],
                "詳細": {
                    "月": dt_fields["月"] if is_midnight_3h else "",
                    "日": day_with_weekday,
                    "時": dt_fields["時"],
                    "天候": rep_weather_code,
                    "降水量": round(max_precip),
                    "気温": round(avg_temp),
                    "風速": round(max_wind),
                    "気圧変化": max_pressure_change_display,
                }
            })

        return {
            "my_mesh_location": my_mesh_location,
            "my_weather_1h": my_weather_1h,
            "my_weather_3h": my_weather_3h
        }
    except requests.exceptions.RequestException as e:
        print(f"Open-Meteo hourly fetch request error: {e}")
        return {}
    except Exception as e:
        print(f"Open-Meteo hourly general error: {e}")
        return {}


def fetch_daily(lat, lon):
    """Fetches and processes daily weather data, excluding past data."""
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,pressure_msl_mean,wind_speed_10m_max"
            "&wind_speed_unit=ms&timezone=Asia%2FTokyo"
            "&past_days=1"
            "&forecast_days=10"
        )
        res = requests.get(url, timeout=15)
        res.raise_for_status()

        daily_raw = res.json().get("daily", {})
        d_times = daily_raw.get("time", [])
        d_codes = daily_raw.get("weather_code", [])
        d_tmax = daily_raw.get("temperature_2m_max", [])
        d_tmin = daily_raw.get("temperature_2m_min", [])
        d_precip_sum = daily_raw.get("precipitation_sum", [])
        d_pop_max = daily_raw.get("precipitation_probability_max", [])
        d_wind = daily_raw.get("wind_speed_10m_max", [])

        today_str = datetime.now(JST).strftime("%Y-%m-%d")

        # 1日あたりの気象数値を独自変数に入れる
        my_weather_1day = []
        for i, t in enumerate(d_times):
            date_part = t.split('T')[0]

            if date_part < today_str:
                continue

            w_code = d_codes[i] if i < len(d_codes) and d_codes[i] is not None else 0
            tmax = d_tmax[i] if i < len(d_tmax) and d_tmax[i] is not None else 0
            tmin = d_tmin[i] if i < len(d_tmin) and d_tmin[i] is not None else 0
            p_sum = d_precip_sum[i] if i < len(d_precip_sum) and d_precip_sum[i] is not None else 0
            p_max = d_pop_max[i] if i < len(d_pop_max) and d_pop_max[i] is not None else 0
            wind = d_wind[i] if i < len(d_wind) and d_wind[i] is not None else 0

            dt_fields = parse_datetime_fields(t)
            pop_val = int(round(p_max, -1)) if isinstance(p_max, (int, float)) and p_max is not None else 0

            my_weather_1day.append({
                "時刻": dt_fields["時刻"],
                "年": dt_fields["年"],
                "詳細": {
                    "月": dt_fields["月"],
                    "日": f"{dt_fields['日']}{dt_fields['曜日']}",
                    "天候": WEATHER_CODE_NAMES.get(w_code, "不明な天気コード"),
                    "降水量": round(p_sum) if isinstance(p_sum, (int, float)) else p_sum,
                    "最高気温": round(tmax) if isinstance(tmax, (int, float)) else tmax,
                    "風速": round(wind) if isinstance(wind, (int, float)) else wind,
                    "降水確率": pop_val,
                }
            })
        return {"my_weather_1day": my_weather_1day}
    except requests.exceptions.RequestException as e:
        print(f"Open-Meteo daily fetch request error: {e}")
        return {}
    except Exception as e:
        print(f"Open-Meteo daily general error: {e}")
        return {}


def fetch_jma():
    """Fetches JMA warning data."""
    try:
        url = "https://www.jma.go.jp/bosai/warning/data/r8/280000.json"
        res = requests.get(url, timeout=15)
        res.raise_for_status()

        raw_data = res.json()
        parser = JMAHyogoParser(raw_data)

        kakogawa_warnings = parser.get_warnings_by_area("2821000")

        if kakogawa_warnings:
            valid_warnings = [w for w in kakogawa_warnings if w.get("警報レベル") is not None]
            if valid_warnings:
                max_level = max(w.get("警報レベル", 0) for w in valid_warnings)
                max_names = "・".join(
                    sorted(list(set(w.get("警報注意報名") for w in valid_warnings if w.get("警報レベル") == max_level)))
                )
            else:
                max_level = 0
                max_names = "発令なし"
        else:
            max_level = 0
            max_names = "発令なし"

        my_jma_warning_kakogawa = {
            "最大気象警報レベル": max_level,
            "最大気象警報種類": max_names,
            "詳細": kakogawa_warnings
        }

        return {
            "debug_jma_warning": raw_data,
            "my_jma_warning_hyogo": parser.get_prefecture_headers(),
            "my_jma_warning_nanbu": parser.get_warnings_by_area("280010"),
            "my_jma_warning_hokubu": parser.get_warnings_by_area("280020"),
            "my_jma_warning_kakogawa": my_jma_warning_kakogawa
        }
    except requests.exceptions.RequestException as e:
        print(f"JMA warning fetch request error: {e}")
        return {
            "debug_jma_warning": [], "my_jma_warning_hyogo": [], "my_jma_warning_nanbu": [],
            "my_jma_warning_hokubu": [], "my_jma_warning_kakogawa": {
                "最大気象警報レベル": 0, "最大気象警報種類": "発令なし", "詳細": []
            }
        }
    except Exception as e:
        print(f"JMA warning general error: {e}")
        return {
            "debug_jma_warning": [], "my_jma_warning_hyogo": [], "my_jma_warning_nanbu": [],
            "my_jma_warning_hokubu": [], "my_jma_warning_kakogawa": {
                "最大気象警報レベル": 0, "最大気象警報種類": "発令なし", "詳細": []
            }
        }


def fetch_weather_data():
    """Manages parallel fetching of all weather and warning data."""
    start_time = time.time()
    data = {}

    with ThreadPoolExecutor(max_workers=3) as executor:
        future_hourly = executor.submit(fetch_hourly, LATITUDE, LONGITUDE)
        future_daily = executor.submit(fetch_daily, LATITUDE, LONGITUDE)
        future_jma = executor.submit(fetch_jma)

        hourly_data = future_hourly.result() or {}
        daily_data = future_daily.result() or {}
        jma_data = future_jma.result() or {}

        data.update(hourly_data)
        data.update(daily_data)
        data.update(jma_data)

    elapsed_time = time.time() - start_time
    data["my_json_updatetime"] = datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S")

    try:
        with open("data.json", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        print(f"Successfully generated data.json in {elapsed_time:.2f} seconds with parallel execution.")
    except IOError as e:
        print(f"Error writing to data.json: {e}")


if __name__ == "__main__":
    fetch_weather_data()
