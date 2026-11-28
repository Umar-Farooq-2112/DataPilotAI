## POST /v1/widgets

**Purpose:** create a widget

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | name | string | yes | | Widget name |

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | |
| name | string | yes | |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 400 | validation_failed | name missing | fix the request |
