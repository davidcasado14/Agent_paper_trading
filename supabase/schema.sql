create table if not exists public.paper_trading_state (
  id text primary key,
  state jsonb not null,
  updated_at timestamptz not null default now()
);

alter table public.paper_trading_state enable row level security;

drop policy if exists paper_trading_state_read on public.paper_trading_state;
create policy paper_trading_state_read
  on public.paper_trading_state
  for select
  using (true);

grant select on public.paper_trading_state to anon, authenticated;
