import json
import boto3
import base64
from decimal import Decimal
from boto3.dynamodb.conditions import Key

dynamodb = boto3.resource("dynamodb")
dust_table    = dynamodb.Table("DustStationData")
system_table  = dynamodb.Table("SystemData")
session_table = dynamodb.Table("DeviceSessions")

# Offset between Jan 1, 1970 (Unix epoch) and Jan 1, 2000 (STM32 RTC epoch)
EPOCH_2000_OFFSET = 946684800

def to_dec(val, default=0):
    """Safely convert float/int to DynamoDB Decimal (rounded to 4 decimal places)."""
    if val is None:
        return Decimal(str(default))
    return Decimal(str(round(float(val), 4)))

def lambda_handler(event, context):
    try:
        # 1. Unwrap payload if arriving via Lambda Function URL / API Gateway
        if "body" in event and event["body"] is not None:
            raw_body = event["body"]
            if event.get("isBase64Encoded", False):
                raw_body = base64.b64decode(raw_body).decode("utf-8")
            payload = json.loads(raw_body) if isinstance(raw_body, str) else raw_body
        else:
            payload = event

        # Only process sensors.qo events (ignore session/health administrative events if any)
        notefile = payload.get("file", "sensors.qo")
        if notefile != "sensors.qo":
            return {"statusCode": 200, "body": json.dumps({"status": f"Ignored {notefile}"})}

        # 2. Extract Device ID and inner Note body (supports both full event and body-only)
        device_id = payload.get("device") or payload.get("best_id") or "dev:351077454460133"
        note_body = payload["body"] if isinstance(payload.get("body"), dict) else payload

        # 3. Determine timestamp (convert STM32 Jan-2000 epoch to standard Unix epoch if needed)
        stm32_ts = int(note_body.get("ts", 0))
        if stm32_ts > 0 and stm32_ts < 1500000000:
            unix_ts = stm32_ts + EPOCH_2000_OFFSET
        else:
            unix_ts = int(payload.get("when", stm32_ts or 0))

        # 4. Extract GPS coordinates from Notehub envelope (best_lat/lon or where_lat/lon)
        lat_raw = payload.get("best_lat", payload.get("where_lat"))
        lon_raw = payload.get("best_lon", payload.get("where_lon"))
        gps_lat = to_dec(lat_raw, 0) if lat_raw is not None else None
        gps_lon = to_dec(lon_raw, 0) if lon_raw is not None else None

        # 5. Extract Dust Sensor fields (defaulting omitted Notecard template 0-values to 0)
        rec    = int(note_body.get("rec", 0))
        pm2_5  = to_dec(note_body.get("pm2_5", 0.0))
        pm10   = to_dec(note_body.get("pm10", 0.0))
        counts = to_dec(note_body.get("counts", 0.0))
        flow   = int(note_body.get("flow", 0))
        dur_s  = int(note_body.get("dur_s", 0))
        err    = int(note_body.get("err", 0))

        # ---------------------------------------------------------------------
        # WRITE 1: Insert Air Quality Record into DustStationData
        # ---------------------------------------------------------------------
        dust_item = {
            "device_id": device_id,
            "timestamp": unix_ts,
            "stm32_ts":  stm32_ts,
            "rec":       rec,
            "pm2_5":     pm2_5,
            "pm10":      pm10,
            "counts":    counts,
            "flow":      flow,
            "dur_s":     dur_s,
            "err":       err,
        }
        if gps_lat is not None and gps_lon is not None:
            dust_item["gps_lat"] = gps_lat
            dust_item["gps_lon"] = gps_lon

        dust_table.put_item(Item=dust_item)

        # ---------------------------------------------------------------------
        # WRITE 2: Insert Hardware Diagnostics Record into SystemData
        # ---------------------------------------------------------------------
        sys_item = {
            "device_id":        device_id,
            "timestamp":        unix_ts,
            "pump_flow_ml_min": flow,
            "error_code":       err,
        }
        if "voltage" in payload:
            sys_item["battery_voltage"] = to_dec(payload["voltage"])
        if "temp" in payload:
            sys_item["system_temperature"] = to_dec(payload["temp"])
        if "bars" in payload:
            sys_item["cellular_bars"] = int(payload["bars"])

        system_table.put_item(Item=sys_item)

        # ---------------------------------------------------------------------
        # WRITE 3: Update Latest Session in DeviceSessions (increment record_count)
        # ---------------------------------------------------------------------
        resp = session_table.query(
            KeyConditionExpression=Key("device_id").eq(device_id),
            ScanIndexForward=False,
            Limit=1
        )
        items = resp.get("Items", [])
        if items:
            latest_session_start = items[0]["session_start_time"]
            update_expr = "SET last_seen = :ts, record_count = if_not_exists(record_count, :zero) + :inc"
            expr_vals = {":ts": unix_ts, ":zero": 0, ":inc": 1}

            if gps_lat is not None and gps_lon is not None:
                update_expr += ", latest_lat = :lat, latest_lon = :lon"
                expr_vals[":lat"] = gps_lat
                expr_vals[":lon"] = gps_lon

            session_table.update_item(
                Key={"device_id": device_id, "session_start_time": latest_session_start},
                UpdateExpression=update_expr,
                ExpressionAttributeValues=expr_vals
            )

        return {
            "statusCode": 200,
            "body": json.dumps({"status": "ok", "device_id": device_id, "rec": rec, "timestamp": unix_ts})
        }

    except Exception as e:
        print(f"Error processing event: {e}")
        return {
            "statusCode": 500,
            "body": json.dumps({"error": str(e)})
        }
