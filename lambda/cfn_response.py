"""CloudFormation custom-resource responses sent directly to the signed URL."""

import json
import urllib.request


def respond(event, status, data, physical_id, reason="See the CloudWatch log stream"):
    body = {
        "Status": status,
        "Reason": reason,
        "PhysicalResourceId": event.get("PhysicalResourceId", physical_id),
        "StackId": event["StackId"],
        "RequestId": event["RequestId"],
        "LogicalResourceId": event["LogicalResourceId"],
        "Data": data,
    }
    send_response(event["ResponseURL"], body)
    return body


def send_response(url, body):
    payload = json.dumps(body).encode()
    request = urllib.request.Request(
        url,
        data=payload,
        method="PUT",
        headers={"Content-Type": "", "Content-Length": str(len(payload))},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        print(f"CloudFormation response accepted: HTTP {response.status}")
