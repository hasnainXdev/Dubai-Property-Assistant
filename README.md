# Dubai Property Assistant

An action taking AI real estate agent that runs on **WhatsApp**. It does not just
answer questions: it searches the live web for real property listings, checks a
real Calendly calendar, books a viewing, and emails the confirmation through a
Gmail MCP server.

The agent is only allowed to say what a tool actually returned. If a listing had
no price in the source, the reply says the price was not stated. If a booking
failed, the customer is told it failed. A confirmation email can only be sent for
a booking that really exists, and the recipient is always the address captured
in that booking.

**Live channel:** WhatsApp. The Telegram channel is built but not in use.
**Demo business:** Dubai Property Hub, Dubai, `Asia/Dubai`, AED.
**Language:** English only.

---

# Demo of Dubai Property Assistant

<p align="center">
  <table>
    <tr>
      <td align="center">
        <video src="./demo/demo-ws-estate-agent.mp4" controls width="960">
          <a href="./demo/demo-ws-estate-agent.mp4">Watch the demo video</a>
        </video>
      </td>
    </tr>
  </table>
</p>


## Architecture

```
WhatsApp Cloud API
      |
      v
POST /webhook/whatsapp  ---> acknowledged immediately, processed in the background
      |
      v
LangGraph tool calling agent  (START -> assistant -> tools -> assistant -> END)
      |
      +--> search_properties     --> Tavily / Brave / DuckDuckGo  -> real listings
      +--> check_viewing_availability --> Calendly REST API     -> real open slots
      +--> book_property_viewing  --> Calendly REST API         -> real booking
      +--> send_viewing_confirmation --> Gmail MCP server       -> real email
```

| Layer | Path | Responsibility |
| --- | --- | --- |
| Channel | `channels/whatsapp.py` | Cloud API payload parsing, reply and progress delivery |
| Agent | `agent/agent.py` | Tool calling graph, bounded iterations, history |
| Prompt | `agent/prompts.py` | System prompt rebuilt per turn from real configuration |
| Contracts | `agent/schemas.py` | Strict Pydantic models shared by tools and services |
| Integrations | `integrations/` | Search, listing extraction, Calendly, Gmail MCP |
| Services | `services/` | Conversation store, booking coordinator, progress, WhatsApp client |
| Tools | `tools/` | The four tools the model can call |
| Config | `config.py` | Every environment variable, validated with `pydantic-settings` |
| Tests | `tests/` | 69 tests, no network calls, no real bookings, no real email |

---

## How the guarantees are enforced

**A confirmation email cannot exist without a booking.** The model can only call
`send_viewing_confirmation(booking_id)`. The email tool looks the booking up in
the database, refuses anything that is not `confirmed`, refuses bookings owned
by another customer, and sends to the address stored in the booking. The model
never supplies the recipient, so it cannot email an address it invented.

**No duplicate bookings or emails.** Every booking carries an idempotency key
derived from the customer email, the requested start time and the property. The
key is unique in SQLite, so a repeated webhook delivery or a repeated request
reuses the existing booking instead of creating a second one. A booking that
already has its confirmation sent will not send another one.

**A failed booking is never reported as a success.** `book_property_viewing`
returns the real status from Calendly. If the slot is not open, the reply offers
the real alternative slots. If the free plan blocks direct scheduling, the reply
contains a real single use scheduling link and no email is sent.

**A failed email never destroys a successful booking.** The booking stays
confirmed, the customer gets the details in chat, and the email can be retried
later without booking again.

**No invented data.** `integrations/listing_extractor.py` only fills a field
when the retrieved text contains it. Everything else stays `None` and is listed
in `unverified_fields`, and the tool payload tells the model that a missing
field was not stated.

**The final reply is checked in code, not only in the prompt.**
`agent/reply_guard.py` runs on every reply and corrects the three ways a small
model can overstate what happened:

- it offers to book a viewing when booking is not configured, so the offer is
  replaced with the real booking page or the business contact address;
- it says a confirmation email was sent when no email tool exists, so the claim
  is replaced with the booking details;
- it says a viewing is booked when the store has no confirmed booking for that
  customer, so the claim is replaced with the real outcome.

Emoji are stripped at the channel boundary, so a customer never receives one.

**Progress messages reflect real work.** "Searching for properties..." is only
sent when a search actually starts, "Checking available viewing times..." only
when the calendar is read, and so on. The same message is never sent twice in
one turn, and an ordinary conversation sends no progress message at all.

**Conversations are isolated.** Everything is keyed by the WhatsApp customer id.
One customer can never see another customer's history, listings, booking or
email address, and the WhatsApp message id is used to drop duplicate webhook
deliveries.

---

## Setup

```bash
git clone <your-repo-url>
cd realestate_agent_for_ws

python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# or, with uv:
uv sync --extra dev

cp .env.example .env      # then fill in the real values
uvicorn main:app --reload
```

`GET /health` returns `{"status": "healthy"}`.
`GET /capabilities` reports which integrations are actually configured on this
deployment, so you can confirm what is live before you talk to a customer.

---

## Configuration

Every variable is declared once in `config.py` and validated on load. Modules
never read `os.environ` directly. `.env` is gitignored; `.env.example` holds
placeholders.

### Required

| Variable | Purpose |
| --- | --- |
| `OPENROUTER_API_KEY` | The LLM. `LLM_API_KEY` is accepted as well. |
| `WHATSAPP_TOKEN` | Permanent WhatsApp Cloud API access token |
| `PHONE_NUMBER_ID` | WhatsApp sender number id |

### Business profile (defaults are the Dubai demo agency)

| Variable | Default |
| --- | --- |
| `BUSINESS_NAME` | `Dubai Property Hub` |
| `BUSINESS_LOCATION` | `Dubai, United Arab Emirates` |
| `BUSINESS_TIMEZONE` | `Asia/Dubai` |
| `BUSINESS_HOURS` | Sunday to Thursday 9:00 AM - 7:00 PM, Friday 2:00 PM - 7:00 PM, Saturday closed |
| `BUSINESS_CURRENCY` | `AED` |
| `BUSINESS_CONTACT_EMAIL` | `viewings@dubai-property-hub.example` |
| `BOOKING_LINK` | public booking page used when self service booking is off |
| `FAQ_1`, `FAQ_2` | property and service details the agent may quote |

### Optional integrations

| Variable | Default | Notes |
| --- | --- | --- |
| `SEARCH_PROVIDER` | `auto` | `auto` prefers Tavily, then Brave, then DuckDuckGo |
| `SEARCH_TAVILY_API_KEY` | empty | Best result quality |
| `SEARCH_BRAVE_API_KEY` | empty | Good quality, separate quota |
| `CALENDLY_TOKEN` | empty | Without it, booking is off and the agent offers the booking page |
| `CALENDLY_EVENT_TYPE_URI` | empty | Auto resolved from the account when empty |
| `GMAIL_MCP_COMMAND` | empty | MCP server started as a stdio process |
| `GMAIL_MCP_ARGS` | empty | Arguments for that command |
| `GMAIL_MCP_URL` | empty | Streamable HTTP MCP server instead of stdio |
| `STORAGE_DATABASE_PATH` | `data/agent.sqlite3` | Conversations, bookings, dedupe |

An integration that is not configured is switched off, not faked. The agent says
plainly that the action is unavailable instead of pretending it happened.

---

## The integrations

### Property search

`integrations/search.py` supports Tavily, Brave and a dependency free
DuckDuckGo scraper, with retries and timeouts. The resolved provider is
reported by `GET /capabilities`. Without an API key the system falls back to
DuckDuckGo, which is free but rate limited and returns mostly listing index
pages rather than individual properties, so prices are often not stated. Add a
Tavily or Brave key for usable results.

### Calendly

Uses the v2 REST API: `GET /users/me`, `GET /event_types`,
`GET /event_type_available_times`, `POST /invitees` and
`POST /scheduling_links`.

`POST /invitees` is the real Scheduling API and needs a **paid** Calendly plan
(free accounts get `403`). When it is unavailable and
`CALENDLY_ALLOW_SCHEDULING_LINK_FALLBACK` is on, the agent falls back to a
single use scheduling link and tells the customer that it is their action to
complete. The free plan never produces a confirmed booking, so it never
produces a confirmation email either.

### Gmail over MCP

`integrations/gmail_mcp_client.py` talks to any MCP server that exposes a send
style tool. It starts the server as a stdio process (or connects to a streamable
HTTP URL), reads the tool list, picks the tool that can send mail and maps the
arguments onto that tool's own input schema.

```env
GMAIL_MCP_COMMAND=uvx
GMAIL_MCP_ARGS=--from gworkspace-mcp workspace-mcp --tools gmail
GMAIL_MCP_ENV={"GOOGLE_CLIENT_ID":"...","GOOGLE_CLIENT_SECRET":"..."}
```

The official Google Gmail MCP server (`gmailmcp.googleapis.com`) can create
drafts but cannot send, so it is not enough on its own for this flow.

---

## Tests

```bash
.venv/bin/python -m pytest -q
# 69 passed
```

The suite is fully offline: the model is scripted, the search provider, the
Calendly client and the Gmail client are stubs, and the WhatsApp client is
replaced by a recorder. No test makes a paid API call, books a real viewing or
sends a real email.

| File | Covers |
| --- | --- |
| `tests/test_agent_workflow.py` | Intent routing, tool use, bounded loops, truthful failures, unknown tool calls |
| `tests/test_booking_workflow.py` | Booking to email dependency, idempotency, partial failure, recipient rules |
| `tests/test_conversation_continuity.py` | Multi turn state, search and slot memory, extraction rules, dedupe |
| `tests/test_whatsapp_channel.py` | Webhook contract, duplicate delivery, progress ordering, customer isolation |
| `tests/test_integrations.py` | Calendly REST calls, Gmail MCP argument mapping, WhatsApp payload shape |
| `tests/test_reply_guard.py` | Unavailable booking offer and false email claim |
| `tests/test_booking_state_guard.py` | Claim of a booking that does not exist |
| `tests/test_config.py` | Defaults, validation, capability report, legacy variable names |

---

## Project layout

```
main.py                     FastAPI app, webhooks, /health, /capabilities
config.py                   All configuration, validated
agent/
  agent.py                  LangGraph tool calling graph
  prompts.py                System prompt, rebuilt every turn
  schemas.py                Strict Pydantic contracts
channels/
  whatsapp.py               Live channel
  telegram.py               Built, not in use
formatters/                 Per channel output formatting
integrations/
  search.py                 Tavily, Brave, DuckDuckGo
  listing_extractor.py      Evidence only field extraction
  calendly_client.py        Calendly REST client
  gmail_mcp_client.py       Gmail MCP client
services/
  conversation_store.py     SQLite conversations, bookings, dedupe
  booking_coordinator.py    Booking and email dependency
  progress.py               Interim progress messages
  whatsapp_client.py        Cloud API sender
tools/
  property_search.py        search_properties
  calendly_tools.py         check_viewing_availability, book_property_viewing
  gmail_tools.py            send_viewing_confirmation
  registry.py               Builds the tool list from the real configuration
agent/
  reply_guard.py            Corrects claims the configuration cannot support
tests/                      69 offline tests
```

---

## Known limitations

- **The LLM is a 14B model.** It follows the tool rules well, but it can still
  offer an action that is not configured. The tool layer blocks anything it
  cannot actually perform, so a mistake never becomes a false claim of success.
- **SQLite is single process.** It is a file database. Running several app
  replicas against the same file over a network filesystem is not supported.
- **DuckDuckGo search is weak.** It is the fallback only. Use Tavily or Brave
  for real listings.
- **No live handoff to a human.** The agent can say it will pass something to a
  consultant, but no queue or dashboard is wired up.
- **No payments, no CRM, no admin UI.** The agent reads public listings and
  writes to the local database only.
- **Telegram is not the active channel.** The channel is built and shares the
  same agent, tools and memory, but WhatsApp is the channel that is deployed and
  verified.

---

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/webhook/whatsapp` | Cloud API webhook, acknowledged fast |
| `GET` | `/webhook/whatsapp` | Meta verification handshake |
| `POST` | `/webhook/telegram` | Telegram webhook (built, unused) |
| `GET` | `/health` | Health check |
| `GET` | `/capabilities` | Which integrations are live right now |
