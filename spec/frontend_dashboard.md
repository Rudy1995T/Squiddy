# Trade Performance Frontend Spec

## Purpose

Build a lightweight operator dashboard for this project so a single user can monitor paper-trading and, later, live-trading performance without reading raw JSON or exporting CSV files.

The dashboard should feel like a trading workstation rather than a generic admin panel, while still staying small enough to serve from the existing FastAPI app on a Raspberry Pi-class device.

## Primary Goal

Answer these questions at a glance:

1. Is the bot healthy and actively trading?
2. Is paper trading making or losing money?
3. Which subnets are currently held?
4. What were the most recent buys, sells, and decisions?
5. Is the strategy in degraded mode or blocked by risk controls?

## Non-Goals

- Manual order entry
- Wallet creation/import flows
- Secret management in the UI
- Editing strategy parameters from the browser in v1
- A multi-user auth system in v1

## Current Backend Surface

The frontend should be designed around the APIs already present in this repo:

- `GET /health`
- `GET /status`
- `GET /positions`
- `GET /paper/performance`
- `GET /decisions/recent`
- `POST /pause`
- `POST /resume`
- `GET /export`

These endpoints already provide enough data for an MVP dashboard.

## Backend Gaps To Close For A Better Dashboard

The current APIs are enough for summary cards, open positions, recent decisions, and recent simulated fills. They are not yet ideal for deeper charting or blotter exploration.

The frontend spec should therefore assume these additions are part of the implementation:

### Required New Endpoints

- `GET /paper/equity?range=24h|7d|30d|all`
  - Returns time-series equity data built from the `metrics` table.
  - Used for the main equity curve chart and drawdown chart.

- `GET /fills/recent?limit=100&side=buy|sell&netuid=<id>`
  - Returns fill history from the `fills` table.
  - Used for the trade blotter and filtering by subnet.

### Nice-To-Have Endpoints

- `GET /paper/positions/history?netuid=<id>`
  - Historical snapshots for a position drilldown view.

- `GET /metrics/recent?limit=500`
  - Raw metrics feed when more than one chart is added later.

If these endpoints are not added in the first implementation pass, the MVP may still launch with:

- summary cards from `GET /paper/performance`
- current holdings from `GET /positions`
- decision feed from `GET /decisions/recent`
- health/mode data from `GET /status`

## Target User

- One operator, usually on a laptop or tablet on the same network as the bot
- Technical enough to understand trading metrics
- Wants fast visibility, not a bloated terminal replacement

## Product Scope

The UI should be a single dashboard route with small supporting panels rather than a large multi-page app.

### Routes

- `/ui`
  - Main dashboard

- `/ui/fills`
  - Expanded trade blotter

- `/ui/decisions`
  - Expanded decision/audit feed

All routes should also work as one responsive layout if we want to avoid a router in v1.

## Information Architecture

The main dashboard should contain these sections in this order:

### 1. Header Bar

Shows:

- Bot name
- Mode badge: `DRY RUN` or `LIVE`
- Pause state
- Kill switch state
- Last rebalance timestamp
- Last exit-watch timestamp
- Manual refresh button
- Pause/resume action button

### 2. KPI Row

Cards:

- Current Equity
- Total Return TAO
- Total Return %
- Realized PnL
- Unrealized PnL
- Win Rate
- Max Drawdown
- Open Positions

### 3. Main Performance Chart

Primary chart:

- Equity curve over time

Secondary overlay or separate mini-chart:

- Drawdown %

Controls:

- Range selector: `24H`, `7D`, `30D`, `ALL`

### 4. Open Positions Table

Columns:

- Netuid
- Symbol
- Alpha Amount
- Entry Price
- Last Price
- Market Value
- Return %
- Peak Price
- Score
- Updated At

### 5. Recent Fills / Trade Blotter

Columns:

- Time
- Side
- Netuid
- Symbol
- Amount TAO
- Amount Alpha
- Executed Price
- Slippage %
- Reason
- Endpoint

### 6. Recent Decisions

Compact audit feed showing:

- Candidate ranking events
- Skips
- Execution rejections
- Fills
- Kill switch events

Each row should show:

- Timestamp
- Decision type
- Symbol/netuid
- Score
- Reason

### 7. System Status Rail

Shows:

- RPC endpoint health
- Degraded mode flag
- Last error
- Export shortcut

## Visual Direction

The design should feel like a purposeful trading desk, not a default SaaS dashboard.

### Look And Feel

- Dark graphite background with faint grid texture
- Warm metallic accent for headers and active controls
- Strong green for gains
- Burnt orange or coral for losses
- Cool steel blue for neutral system state

### Typography

- Headings: `Space Grotesk`
- Numeric and table-heavy content: `IBM Plex Mono`
- Body copy: `Source Sans 3`

### Layout Personality

- Dense but readable
- Clear hierarchy
- Minimal wasted space
- Data-first presentation

## Design Tokens

Suggested CSS variables:

```css
:root {
  --bg: #0c1117;
  --bg-elevated: #131b24;
  --panel: rgba(19, 27, 36, 0.82);
  --border: rgba(195, 161, 92, 0.18);
  --text: #eef3f7;
  --muted: #98a8b8;
  --accent: #c3a15c;
  --gain: #3ecf8e;
  --loss: #ff7b72;
  --info: #6cb6ff;
}
```

## Frontend Stack Recommendation

Use a prebuilt static frontend served by FastAPI.

### Recommended Stack

- React
- TypeScript
- Vite for local development builds
- `uPlot` or `Recharts` for charts
- Plain CSS modules or a small design-token stylesheet

### Why

- We want richer state handling than server-rendered templates alone
- We still avoid Node in production by serving a compiled static bundle
- This keeps Pi deployment simple while keeping iteration pleasant in development

## Alternative Lightweight Option

If we want to minimize moving parts further:

- FastAPI-served HTML
- Alpine.js or HTMX
- Chart.js

This is acceptable, but the recommended direction is the static React bundle because the data tables and live state composition will grow quickly.

## File/Folder Proposal

```text
frontend/
  index.html
  src/
    main.tsx
    app.tsx
    routes/
    components/
      kpi-card.tsx
      equity-chart.tsx
      positions-table.tsx
      fills-table.tsx
      decision-feed.tsx
      status-rail.tsx
    api/
      client.ts
      types.ts
    styles/
      tokens.css
      app.css
```

FastAPI integration:

```text
subnet_trader/
  ui.py
  static/
```

The final built assets should be mounted under `/ui`.

## API Contracts

### Existing `GET /paper/performance`

Frontend assumes a payload containing:

- `available`
- `dry_run`
- `initial_cash_tao`
- `cash_tao`
- `current_equity_tao`
- `total_return_tao`
- `total_return_pct`
- `realized_pnl_tao`
- `unrealized_pnl_tao`
- `winning_sells`
- `losing_sells`
- `sell_count`
- `trade_count`
- `open_positions`
- `win_rate_pct`
- `max_drawdown_pct`
- `equity_peak_tao`
- `recent_fills`
- `open_position_details`

### Proposed `GET /paper/equity`

Response:

```json
{
  "range": "30d",
  "points": [
    {
      "timestamp": "2026-03-17T15:00:00+00:00",
      "equity_tao": 108.42,
      "cash_tao": 23.10,
      "drawdown_pct": 1.83,
      "kill_switch": false
    }
  ]
}
```

### Proposed `GET /fills/recent`

Response:

```json
{
  "items": [
    {
      "created_at": "2026-03-17T15:00:00+00:00",
      "netuid": 19,
      "symbol": "SN19",
      "side": "buy",
      "amount_tao": 4.0,
      "amount_alpha": 188.2,
      "price_tao": 0.02125,
      "slippage_pct": 1.7,
      "endpoint": "wss://api.taostats.io/api/v1/rpc/ws/finney_lite",
      "reason": "target_allocation",
      "dry_run": true
    }
  ]
}
```

## Refresh Strategy

Use polling, not websockets, in v1.

### Poll Intervals

- `/status`: every 15 seconds
- `/paper/performance`: every 30 seconds
- `/positions`: every 30 seconds
- `/decisions/recent`: every 60 seconds
- `/paper/equity`: every 60 seconds or on range change
- `/fills/recent`: every 60 seconds

### Refresh Rules

- Pause polling when the tab is backgrounded if easy to implement
- Manual refresh should invalidate all data immediately
- Show a stale badge if any panel has not refreshed in > 2 polling cycles

## Empty, Loading, And Error States

### Empty State

When no trades exist yet:

- Show `No paper trades recorded yet`
- Show `Bot is collecting signals and waiting for valid entries`
- Still render KPI cards with zeros

### Loading State

- Skeleton KPI cards
- Chart shimmer placeholder
- Table row placeholders

### Error State

- Non-blocking inline panel error
- Keep last successful data on screen
- Show last error timestamp

## Mobile And Tablet Behavior

The dashboard must work well on:

- Desktop at 1440px width
- Laptop at 1280px
- Tablet at 768px
- Mobile down to 390px

Responsive rules:

- KPI row collapses to 2 columns on tablet
- Tables become horizontally scrollable cards on mobile
- Status rail collapses beneath the chart on smaller screens

## Accessibility

- Text contrast must meet WCAG AA
- Do not rely on color alone for gains/losses
- Add icons or arrow indicators next to green/red values
- Keyboard focus states must be visible
- Charts should include summary text beneath them

## Security And Operational Constraints

- No secrets exposed to the frontend
- Frontend reads only from local FastAPI endpoints
- Any live-mode control buttons must use explicit confirm dialogs
- `/pause` and `/resume` should require confirmation in the UI

## Recommended MVP Scope

Ship this first:

1. `/ui` dashboard shell
2. KPI row
3. Equity chart
4. Open positions table
5. Recent fills table
6. Recent decisions feed
7. Pause/resume controls
8. Status panel

## Phase 2 Scope

- Subnet drilldown drawer
- Filters on the fills table
- Export buttons in the UI
- Theme toggle if desired
- Decision search

## Acceptance Criteria

- Dashboard loads successfully from the FastAPI app with no external frontend server in production
- Operator can tell within 10 seconds whether the bot is profitable, paused, unhealthy, or in degraded mode
- Equity chart renders from backend metrics data
- Recent fills render from API data and update without full page reload
- Open positions match `GET /positions`
- Pause/resume actions work from the UI
- Empty state is clear when there are no trades yet
- Layout is usable on both desktop and mobile

## Implementation Notes For This Repo

- Keep the frontend served by the existing FastAPI process
- Prefer a static asset build mounted under `/ui`
- The frontend should treat `DRY_RUN=true` as a first-class mode and make it visually explicit
- If the backend additions are deferred, build the dashboard to degrade gracefully using the existing summary endpoint

## Assumptions

- The dashboard is primarily for monitoring, not active trade management
- A local-network deployment is acceptable for v1
- Historical performance charts will come from the `metrics` table
- Fills will remain stored in SQLite and exposed via JSON endpoints
