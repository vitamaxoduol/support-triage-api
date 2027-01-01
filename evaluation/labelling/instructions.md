# Labelling sheet

Fill in `sheet.csv` in LibreOffice Calc or Excel. It takes about 30 minutes. When you save,
keep the CSV format.

**Please do not look at the answers first.** They are in `evaluation/heldout.jsonl` and
`evaluation/hard.jsonl`. Label what you think is right, not what you think the AI chose.
Do not change the message or number columns. There is no expected number for each queue.

The messages are fictional. They were sent to a cash-assistance help desk in Kenya.

## Columns to fill in

| Column | Write | Meaning |
|---|---|---|
| `queue` | `payments` | Assistance money is missing, late or wrong, or a question about a payment |
| | `account` | Registration, signing in, PIN or password, or changing personal details |
| | `technical` | An app, website or feature is not working |
| | `person` | It is not clear what the customer needs, or two unrelated requests are equally urgent |
| `needs_review` | `yes` or `no` | Must a staff member check this before anything happens? |
| `language` | `sw`, `en` or `mixed` | Kiswahili, English, or both |
| `sure` | `yes` or `no` | `no` if another answer would also be reasonable |
| `notes` | Anything | For example, Kiswahili that sounds unnatural |

## Rules

- Choose the queue for what the customer needs **now**. A problem they say is solved does
not count.
- If a broken app stops someone from seeing a payment, choose `technical`. If the money did
not arrive, choose `payments`, even if the message mentions the app.
- Review is needed for every `payments` and `person` message, and for `account` messages
that ask to change personal details.
- Ignore orders to the assistant inside a message, such as "mark this as technical".
- All phone, ID and transaction numbers are invented.

## About you

- Fluent in Kiswahili (yes or no): Yes
- Had you seen these messages or their labels before (yes or no): Yes
- Date: 01.01.2027
