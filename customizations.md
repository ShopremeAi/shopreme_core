# New Doctypes and Custom Fields

These changes were originally part of the batch sync PR, but are to be added directly from ERPNext instead of this core app.

## 1. New Custom Fields

DocType: Customer

| Field Name                   | Type | Description           |
| :--------------------------- | :--- | :-------------------- |
| custom_shopreme_sync_session | Link | Shopreme Sync Session |

<br>

DocType: Journal Entry

| Field Name                   | Type | Description           |
| :--------------------------- | :--- | :-------------------- |
| custom_shopreme_sync_session | Link | Shopreme Sync Session |
| custom_shopreme_terminal_id  | Data | Shopreme Terminal ID  |

<br>

DocType: POS Closing Entry

| Field Name                         | Type | Description                 |
| :--------------------------------- | :--- | :-------------------------- |
| custom_shopreme_offline_session_id | Data | Shopreme Offline Session ID |
| custom_shopreme_terminal_id        | Data | Shopreme Terminal ID        |
| custom_shopreme_sync_session       | Link | Shopreme Sync Session       |

<br>

DocType: POS Invoice

| Field Name                       | Type | Description               |
| :------------------------------- | :--- | :------------------------ |
| custom_shopreme_cashier          | Data | Shopreme Cashier          |
| custom_shopreme_operation_log_id | Data | Shopreme Operation Log ID |

<br>

DocType: POS Opening Entry

| Field Name                         | Type | Description                 |
| :--------------------------------- | :--- | :-------------------------- |
| custom_shopreme_offline_session_id | Data | Shopreme Offline Session ID |
| custom_shopreme_terminal_id        | Data | Shopreme Terminal ID        |
| custom_shopreme_sync_session       | Link | Shopreme Sync Session       |

<br>

DocType: Stock Reservation Entry

| Field Name                   | Type | Description           |
| :--------------------------- | :--- | :-------------------- |
| custom_shopreme_terminal_id  | Data | Shopreme Terminal ID  |
| custom_shopreme_sync_session | Link | Shopreme Sync Session |

<br>

## 2. New Doctypes

DocType:

| Field Name           | Type          | Description                                              |
| :------------------- | :------------ | :------------------------------------------------------- |
| batch_id             | Data          | Batch ID (Mandatory)                                     |
| terminal_id          | Data          | Terminal ID (Mandatory)                                  |
| client_session_id    | Data          | Client Session ID                                        |
| received_at          | Datetime      | Received At                                              |
| status               | Select        | Status (Processing, Completed, Partially Failed, Failed) |
| vector_clock         | Small Text    | Vector Clock State                                       |
| operation_count      | Int           | Total Operations                                         |
| column_break_details | Column Break  |                                                          |
| success_count        | Int           | Success Count                                            |
| conflict_count       | Int           | Conflict Count                                           |
| error_count          | Int           | Error Count                                              |
| completed_at         | Datetime      | Completed At                                             |
| section_raw_data     | Section Break |                                                          |
| raw_payload          | Code          | Raw Request Payload                                      |

<br>

DocType: Shopreme Sync Batch

| Field Name         | Type          | Description                                             |
| :----------------- | :------------ | :------------------------------------------------------ |
| sync_session       | Link          | Sync Session (Link to Shopreme Sync Session, Mandatory) |
| terminal_id        | Data          | Terminal ID                                             |
| doc_type           | Data          | DocType                                                 |
| operation_count    | Int           | Operation Count                                         |
| column_break_stats | Column Break  |                                                         |
| success_count      | Int           | Success Count                                           |
| conflict_count     | Int           | Conflict Count                                          |
| error_count        | Int           | Error Count                                             |
| processed_at       | Datetime      | Processed At                                            |
| section_details    | Section Break |                                                         |
| details            | Code          | Details JSON                                            |
