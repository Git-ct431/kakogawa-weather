from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import json
import time
import requests

# 座標（JR加古川駅周辺・小数点以下2桁）
LATITUDE = 34.77
LONGITUDE = 134.84
JST = timezone(timedelta(hours=9))

# 曜日の漢字変換用リスト
WEEKDAYS_JP = ["月", "火", "水", "木", "金", "土", "日"]

# --- 天気コードと日本語名称のマッピング ---
WEATHER_CODE_NAMES = {
    0: "晴れ", 1: "晴れ", 2: "曇り", 3: "曇り", 45: "霧", 48: "霧 凍結", 
    51: "L1 霧雨", 53: "L2 霧雨", 55: "L3 霧雨", 56: "L1 霧雨 凍結", 
    57: "L2 霧雨 凍結", 61: "L1 雨", 63: "L2 雨", 65: "L3 雨", 66: "L1 雨 凍結", 
    67: "L2 雨 凍結", 71: "L1 雪", 73: "L2 雪", 75: "L3 雪", 77: "L1 雪", 
    80: "L1 雨 時々", 81: "L2 雨 時々", 82: "L3 雨 時々", 85: "L1 雪 時々", 
    86: "L2 雪 時々", 95: "L1 雷", 96: "L2 雷 雹", 99: "L3 雷 雹"
}
# -------------------------------------------------------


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

# 気圧変動のマッピング (4段階)
RISK_LEVEL_MAPPING = {
    0: "安定",  # 旧 0, 1 (安定)
    1: "変動", # 旧 2 (緩やかな変化)
    2: "強く変動",  # 旧 3, 4 (中〜速い変化)
    3: "急激変動" # 旧 5 (最も速い変化)
}


def get_warning_level(w_code):
    """Returns the alert level for a given warning code."""
    if not w_code:
        return None
    return WARNING_CODE_LEVELS.get(w_code, 1)


def get_pressure_risk_level(pressure_history):
    """
    Determines pressure change risk level based on the trend over the provided history.
    Returns: 0 (変化なし) to 5 (極めて危険な急激な変化).
    """
    if len(pressure_history) < 3:
        # データが不足している場合は、最大変化量に基づいて暫定的にリスク判定
        if len(pressure_history) == 2:
             diff = abs(pressure_history[-1] - pressure_history[-2])
             # 変化が大きければ1、そうでなければ0
             return 1 if diff > 0.5 else 0
        return 0

    # 最後の3ポイントを使用: P_t, P_t-1, P_t-2
    P_t = pressure_history[-1]
    P_t_minus_2 = pressure_history[-3]

    # 3時間あたりの平均変化量 (hPa)
    total_change = P_t - P_t_minus_2
    avg_change = total_change / 2 # 変化は2回分（t-2 -> t-1, t-1 -> t）なので2で割る

    # 変化の速さ（Rate of Change: hPa/hour）
    rate_of_change = abs(avg_change) / 2

    # 傾向評価
    is_falling = avg_change < 0

    # --- リスクレベル判定ロジック (0-5のスコアを算出) ---
    
    # Level 5: 極めて速い変化（下降/上昇問わず）
    if rate_of_change >= 2.5: 
        return 5 
    
    # Level 4: 速い下降トレンド (降下リスクに重み)
    elif is_falling and rate_of_change >= 1.5:
        return 4
    
    # Level 3: 速い上昇トレンド / 緩やかな下降トレンド
    elif is_falling and rate_of_change >= 0.75:
        return 3 # やや強い下降トレンド
    elif not is_falling and rate_of_change >= 1.2:
        return 3 # やや強い上昇トレンド
    
    # Level 2: 緩やかな変化トレンド
    elif is_falling and rate_of_change >= 0.5:
        return 2 # 緩やかな下降トレンド
    elif not is_falling and rate_of_change >= 0.5:
        return 2 # 緩やかな上昇トレンド
    
    # Level 0: 安定
    else:
        return 0


def map_risk_score(score):
    """Maps the internal 0-5 risk score to the 4 UI-friendly categories."""
    # Score 0, 1 -> 変化なし
    if score <= 1:
        return RISK_LEVEL_MAPPING[0] 
    # Score 2 -> 軽度の変動
    elif score == 2:
        return RISK_LEVEL_MAPPING[1] 
    # Score 3, 4 -> 強く変動
    elif score >= 3 and score <= 4:
        return RISK_LEVEL_MAPPING[2] 
    # Score 5 -> 極めて急激
    else: # score == 5
        return RISK_LEVEL_MAPPING[3] 


def parse_datetime_fields(time_str):
    """Parses a time string into structured date fields."""
    try:
        # Attempt to parse ISO format, handling potential timezone offsets or lack thereof
        if time_str.endswith('Z'):
            dt = datetime.fromisoformat(time_str[:-1] + '+00:00')
        else:
            dt = datetime.fromisoformat(time_str)
        
        # Convert to JST for consistent display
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
        # Fallback for unparsable time strings
        return {
            "時刻": time_str,
            "年": 0,
            "月": "00",
            "日": "00",
            "曜日": "",
            "時": "00"
        }


# 気象庁データ専用のパーサークラス (変更なし)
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
    """Fetches and processes hourly weather data, excluding past data. (リスクマッピングを適用)"""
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
                continue # Exclude past data

            # Populate the raw hourly list with safe checks
            base_1h_list.append({
                "time_1h": t,
                "temperature_1h": temps[i] if i < len(temps) and temps[i] is not None else 0.0,
                "precipitation_1h": precips[i] if i < len(precips) and precips[i] is not None else 0.0,
                "wind_speed_1h": winds[i] if i < len(winds) and winds[i] is not None else 0.0,
                "pressure_1h": pressures[i] if i < len(pressures) and pressures[i] is not None else 0.0,
                "precipitation_probability_1h": pop_list[i] if i < len(pop_list) and pop_list[i] is not None else 0,
                "weather_code_1h": weather_codes[i] if i < len(weather_codes) and weather_codes[i] is not None else 0,
            })

        # 1時間あたりの気象数値を独自変数に入れる (New order: Month, DateWeekday, Hour, WeatherCodeName, Precip, Temp, Wind, PressureChange)
        my_weather_1h = []
        for i, item in enumerate(base_1h_list):
            # Pressure history: Need at least 3 points (P_i, P_i-1, P_i-2)
            pressure_history = []
            if i >= 2:
                pressure_history = [
                    base_1h_list[i - 2]["pressure_1h"],
                    base_1h_list[i - 1]["pressure_1h"],
                    item["pressure_1h"]
                ]
            else:
                 # データ不足時は、計算をスキップするか、暫定的な値を設定
                pressure_history = [0.0] * (3 - i) + ([item["pressure_1h"]] if i == 2 else [0.0, 0.0, item["pressure_1h"]])


            # Use the sophisticated trend calculation (Returns 0-5)
            internal_risk_score = get_pressure_risk_level(pressure_history)
            
            # Map the score to the 4 UI categories
            display_risk_level = map_risk_score(internal_risk_score)
            
            w_code = item["weather_code_1h"]
            time_str = item["time_1h"]
            dt_fields = parse_datetime_fields(time_str)
            
            # Combine Day and Weekday into DateWeekday
            date_weekday = f"{dt_fields['日']}{dt_fields['曜日']}"

            is_midnight = (dt_fields["時"] == "00")

            my_weather_1h.append({
                "時刻": dt_fields["時刻"],
                "年": dt_fields["年"],
                "詳細": {
                    "月": dt_fields["月"] if is_midnight else "",
                    "日付曜日": date_weekday, # 統合されたフィールド
                    "時": dt_fields["時"],
                    "天気コード名": WEATHER_CODE_NAMES.get(w_code, "不明な天気コード"),
                    "降水量": round(item["precipitation_1h"]),
                    "気温": round(item["temperature_1h"]),
                    "風速": round(item["wind_speed_1h"]),
                    "気圧変化": display_risk_level, # 4段階のUI表現
                }
            })

        # 3時間あたりの気象数値を独自変数に入れる (Consolidation step)
        my_weather_3h = []
        for i in range(0, len(my_weather_1h), 3):
            chunk = my_weather_1h[i : i + 3]
            if not chunk:
                break

            # Calculate aggregated values
            avg_temp = sum(c["詳細"]["気温"] for c in chunk) / len(chunk)
            max_precip = max(c["詳細"]["降水量"] for c in chunk)
            max_wind = max(c["詳細"]["風速"] for c in chunk)
            
            # 3時間分の気圧リスクを統合: 最も高いリスクを採用
            # 内部スコアを再計算し、最大値を取得
            internal_scores = [get_pressure_risk_level(
                [base_1h_list[i-2]["pressure_1h"], base_1h_list[i-1]["pressure_1h"], base_1h_list[i]["pressure_1h"]]
            ) for i in range(i, min(i+3, len(base_1h_list))) if i >= 2]
            
            max_internal_score = max(internal_scores) if internal_scores else 0
            
            # Map the max score to the 4 UI categories
            max_pressure_risk_display = map_risk_score(max_internal_score)
            
            # 3時間分の天気コードから代表コードを決定 (最初の要素を採用)
            rep_weather_code = chunk[0]["詳細"]["天気コード名"]

            time_str = base_1h_list[i]["time_1h"]
            dt_fields = parse_datetime_fields(time_str)
            
            # Combine Day and Weekday into DateWeekday
            date_weekday = f"{dt_fields['日']}{dt_fields['曜日']}"

            is_midnight_3h = (dt_fields["時"] == "00")

            # New order: Month, DateWeekday, Hour, WeatherCodeName, Precip, Temp, Wind, PressureChange
            my_weather_3h.append({
                "時刻": dt_fields["時刻"],
                "年": dt_fields["年"],
                "詳細": {
                    "月": dt_fields["月"] if is_midnight_3h else "",
                    "日付曜日": date_weekday, # 統合されたフィールド
                    "時": dt_fields["時"],
                    "天気コード名": rep_weather_code,
                    "降水量": round(max_precip),
                    "気温": round(avg_temp),
                    "風速": round(max_wind),
                    "気圧変化": max_pressure_risk_display, # 4段階のUI表現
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
    """Fetches and processes daily weather data, excluding past data. (変更なし)"""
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
            # Robustly extract date part regardless of T separator presence
            date_part = t.split('T')[0] 

            # Exclude past data
            if date_part < today_str:
                continue

            # Safe data retrieval
            w_code = d_codes[i] if i < len(d_codes) and d_codes[i] is not None else 0
            tmax = d_tmax[i] if i < len(d_tmax) and d_tmax[i] is not None else 0
            tmin = d_tmin[i] if i < len(d_tmin) and d_tmin[i] is not None else 0
            p_sum = d_precip_sum[i] if i < len(d_precip_sum) and d_precip_sum[i] is not None else 0
            p_max = d_pop_max[i] if i < len(d_pop_max) and d_pop_max[i] is not None else 0
            wind = d_wind[i] if i < len(d_wind) and d_wind[i] is not None else 0

            dt_fields = parse_datetime_fields(t)

            # Rounding and adjustment
            pop_val = int(round(p_max, -1)) if isinstance(p_max, (int, float)) and p_max is not None else 0

            my_weather_1day.append({
                "時刻": dt_fields["時刻"],
                "年": dt_fields["年"],
                "詳細": {
                    "月": dt_fields["月"], # 1. 月
                    "日付曜日": f"{dt_fields['日']}{dt_fields['曜日']}", # 統合されたフィールド
                    "天気コード名": WEATHER_CODE_NAMES.get(w_code, "不明な天気コード"), # 2. 天気コード名
                    "降水量": round(p_sum) if isinstance(p_sum, (int, float)) else p_sum, # 3. 降水量
                    "最高気温": round(tmax) if isinstance(tmax, (int, float)) else tmax, # 4. 最高気温
                    "風速": round(wind) if isinstance(wind, (int, float)) else wind, # 5. 風速
                    "降水確率": pop_val, # 6. 降水確率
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
    """Fetches JMA warning data. (変更なし)"""
    try:
        url = "https://www.jma.go.jp/bosai/warning/data/r8/280000.json"
        res = requests.get(url, timeout=15)
        res.raise_for_status()

        raw_data = res.json()
        parser = JMAHyogoParser(raw_data)

        # Fetch specific area data
        kakogawa_warnings = parser.get_warnings_by_area("2821000")

        # Aggregate max level and names for Kakogawa City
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

        # Collecting results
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
