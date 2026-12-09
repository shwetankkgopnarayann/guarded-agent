-- The assistant's activity log with user feedback, and its per-user memory. Postgres.
--
-- agent_turns: one row per answered chat or confirm request: what was asked, the reply, which tools ran, any change
-- proposed, time taken. The person can rate their own turn (+1 / -1, optional comment); admins read the log.
-- The user's login token is never stored here.
-- agent_memory: short facts a user asked the assistant to remember, added and removed only through a Confirm card;
-- given to the model on that user's turns.
--
-- ADAPT: user_id is bigint here; use your users table's key type (and a foreign key if you want one).
-- LangGraph's own checkpoint tables are created by agent.setup_checkpoints(), not by this file.
create table if not exists agent_turns (
  id          bigserial primary key,
  thread_id   text not null,
  user_id     bigint not null,
  kind        text not null default 'chat' check (kind in ('chat', 'confirm')),
  message     text,
  reply       text,
  tools_used  jsonb not null default '[]'::jsonb,
  pending     jsonb,
  ms          int,
  error       text,
  rating      smallint check (rating in (-1, 1)),
  comment     text,
  rated_at    timestamptz,
  created_at  timestamptz not null default now()
);
create index if not exists agent_turns_user on agent_turns(user_id, created_at desc);
create index if not exists agent_turns_rated on agent_turns(rating) where rating is not null;

-- agent_confirms: one row per answered Confirm card, so a second click on the same card, even on another worker,
-- changes nothing.
create table if not exists agent_confirms (
  pending_id  text primary key,
  user_id     bigint not null,
  created_at  timestamptz not null default now()
);

create table if not exists agent_memory (
  id          bigserial primary key,
  user_id     bigint not null,
  fact        text not null check (length(fact) between 3 and 200),
  created_at  timestamptz not null default now()
);
create index if not exists agent_memory_user on agent_memory(user_id, id);
