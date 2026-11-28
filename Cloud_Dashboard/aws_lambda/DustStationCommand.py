import os
import json
import urllib.request
import urllib.error
import boto3
from boto3.dynamodb.conditions import Key

dynamodb = boto3.resource("dynamodb")
customers_table = dynamodb.Table("CustomerAccounts")
sessions_table  = dynamodb.Table("DeviceSessions")

NOTEHUB_TOKEN   = os.environ.get("NOTEHUB_TOKEN", "").strip()
NOTEHUB_APP_UID = os.environ.get("NOTEHUB_APP_UID", "app:d31321a1-db93-4b33-bcc1-8a814bd3b6f3").strip()

def lambda_handler(event, context):
    try:
        # 1. Accept parameters from either GET query string or POST JSON body
        qs = event.get("queryStringParameters") or {}
        body_params = {}
        if "body" in event and event["body"]:
            try:
                body_params = json.loads(event["body"]) if isinstance(event["body"], str) else event["body"]
            except Exception:
                body_params = {}

        access_token = (
            qs.get("token")
            or qs.get("access_token")
            or body_params.get("access_token")
            or event.get("access_token")
        )
        device_id = (
            qs.get("device_id")
            or body_params.get("device_id")
            or event.get("device_id")
        )

        if not access_token or not device_id:
            return {
                "statusCode": 400,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": "Missing access_token or device_id"})
            }

        # 2. Verify Customer Account & Device Ownership in CustomerAccounts
        cust_resp = customers_table.get_item(Key={"access_token": access_token})
        customer = cust_resp.get("Item")
        if not customer or customer.get("account_status", "active") != "active":
            return {
                "statusCode": 401,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": "Invalid or inactive access_token"})
            }

        allowed_devices = customer.get("device_ids", [])
        if device_id not in allowed_devices:
            return {
                "statusCode": 403,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": f"Device {device_id} is not authorized for this account"})
            }

        # 3. Build the command payload to send into Notehub data.qi
        cmd_body = body_params.get("command") if isinstance(body_params.get("command"), dict) else {}

        # Also support convenient GET query parameters (e.g. ?led=on&interval_sec=300&duration_sec=7&power_mode=live)
        if "led" in qs:
            cmd_body["led"] = qs["led"]
        if "interval_sec" in qs:
            cmd_body["interval_sec"] = int(qs["interval_sec"])
        if "duration_sec" in qs:
            cmd_body["duration_sec"] = int(qs["duration_sec"])
        if "power_mode" in qs:
            cmd_body["power_mode"] = qs["power_mode"]

        if not cmd_body:
            return {
                "statusCode": 400,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": "Empty command body"})
            }

        # 4. Forward the command note to Notehub.io REST API (/notes/data.qi)
        if not NOTEHUB_TOKEN:
            return {
                "statusCode": 500,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": "NOTEHUB_TOKEN environment variable is not set in Lambda"})
            }

        notehub_url = f"https://api.notehub.io/v1/projects/{NOTEHUB_APP_UID}/devices/{device_id}/notes/data.qi"
        notehub_payload = json.dumps({"body": cmd_body}).encode("utf-8")

        req = urllib.request.Request(
            notehub_url,
            data=notehub_payload,
            headers={
                "Authorization": f"Bearer {NOTEHUB_TOKEN}",
                "Content-Type": "application/json"
            },
            method="POST"
        )

        with urllib.request.urlopen(req, timeout=10) as resp:
            nh_resp_text = resp.read().decode("utf-8")
            nh_resp_json = json.loads(nh_resp_text) if nh_resp_text else {}

        # 5. Update DeviceSessions in DynamoDB if interval_sec or duration_sec was changed
        if "interval_sec" in cmd_body or "duration_sec" in cmd_body:
            sess_resp = sessions_table.query(
                KeyConditionExpression=Key("device_id").eq(device_id),
                ScanIndexForward=False,
                Limit=1
            )
            items = sess_resp.get("Items", [])
            if items:
                latest_start = items[0]["session_start_time"]
                updates = []
                vals = {}
                if "interval_sec" in cmd_body:
                    updates.append("sample_interval_sec = :iv")
                    vals[":iv"] = int(cmd_body["interval_sec"])
                if "duration_sec" in cmd_body:
                    updates.append("sample_duration_sec = :du")
                    vals[":du"] = int(cmd_body["duration_sec"])
                sessions_table.update_item(
                    Key={"device_id": device_id, "session_start_time": latest_start},
                    UpdateExpression="SET " + ", ".join(updates),
                    ExpressionAttributeValues=vals
                )

        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({
                "status": "queued_to_notehub",
                "device_id": device_id,
                "command_sent": cmd_body,
                "notehub_response": nh_resp_json
            })
        }

    except urllib.error.HTTPError as he:
        err_msg = he.read().decode("utf-8", errors="ignore")
        return {
            "statusCode": he.code,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"error": f"Notehub API HTTP {he.code}: {err_msg}"})
        }
    except Exception as e:
        return {
            "statusCode": 500,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"error": str(e)})
        }
