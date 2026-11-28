import json
import boto3
from decimal import Decimal
from boto3.dynamodb.conditions import Key

dynamodb = boto3.resource("dynamodb")
customers_table = dynamodb.Table("CustomerAccounts")
sessions_table  = dynamodb.Table("DeviceSessions")
dust_table      = dynamodb.Table("DustStationData")
pid_table       = dynamodb.Table("PIDData")
system_table    = dynamodb.Table("SystemData")

class DecimalEncoder(json.JSONEncoder):
    """Converts DynamoDB Decimal types to standard int or float for JSON."""
    def default(self, obj):
        if isinstance(obj, Decimal):
            return int(obj) if obj % 1 == 0 else float(obj)
        return super().default(obj)

def lambda_handler(event, context):
    try:
        # 1. Extract access_token and optional limit from GET query string or POST JSON body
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
        limit = int(qs.get("limit") or body_params.get("limit") or 100)

        if not access_token:
            return {
                "statusCode": 400,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": "Missing access_token parameter"})
            }

        # 2. Verify Customer Account in CustomerAccounts table
        cust_resp = customers_table.get_item(Key={"access_token": access_token})
        customer = cust_resp.get("Item")

        if not customer or customer.get("account_status", "active") != "active":
            return {
                "statusCode": 401,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": "Invalid or inactive access token"})
            }

        device_ids = customer.get("device_ids", [])

        # 3. Fetch Session Info, Dust Readings, PID Readings, and System Status for each assigned station
        stations = []
        for dev_id in device_ids:
            # Latest session info
            sess_resp = sessions_table.query(
                KeyConditionExpression=Key("device_id").eq(dev_id),
                ScanIndexForward=False,
                Limit=1
            )
            latest_session = sess_resp["Items"][0] if sess_resp.get("Items") else {
                "device_id": dev_id,
                "status": "inactive",
                "notesName": f"Unconfigured ({dev_id[-6:]})",
                "notesLocation": "Not deployed",
                "record_count": 0
            }

            # Latest Dust readings (sorted oldest -> newest for charting)
            dust_resp = dust_table.query(
                KeyConditionExpression=Key("device_id").eq(dev_id),
                ScanIndexForward=False,
                Limit=limit
            )
            dust_readings = list(reversed(dust_resp.get("Items", [])))

            # Latest PID readings (sorted oldest -> newest)
            pid_resp = pid_table.query(
                KeyConditionExpression=Key("device_id").eq(dev_id),
                ScanIndexForward=False,
                Limit=limit
            )
            pid_readings = list(reversed(pid_resp.get("Items", [])))

            # Latest System diagnostics (sorted oldest -> newest)
            sys_resp = system_table.query(
                KeyConditionExpression=Key("device_id").eq(dev_id),
                ScanIndexForward=False,
                Limit=limit
            )
            sys_readings = list(reversed(sys_resp.get("Items", [])))

            stations.append({
                "device_id": dev_id,
                "session": latest_session,
                "dust_data": dust_readings,
                "pid_data": pid_readings,
                "system_data": sys_readings
            })

        result = {
            "customer_name": customer.get("customer_name", "Customer"),
            "access_token": access_token,
            "station_count": len(stations),
            "stations": stations
        }

        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(result, cls=DecimalEncoder)
        }

    except Exception as e:
        print(f"Query Error: {e}")
        return {
            "statusCode": 500,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"error": str(e)})
        }
