-- Twiggy schema. Safe to run again: every statement is "if not exists".

-- Who someone is. Food rules live in profiles, so a login change never touches safety data.
create table if not exists users (
    id            uuid primary key default gen_random_uuid(),
    email         text unique not null,
    password_hash text,                                   -- null for eval users: they can only use their token
    name          text not null,
    is_eval       boolean not null default false,
    created_at    timestamptz not null default now()
);

create table if not exists profiles (
    user_id        uuid primary key references users(id) on delete cascade,
    diet           text not null check (diet in ('veg', 'jain', 'eggetarian', 'nonveg')),
    allergens      text[] not null default '{}',
    default_budget integer check (default_budget > 0),    -- null means no default budget
    city           text not null,
    address_line   text not null,
    lat            double precision not null,
    lng            double precision not null,
    updated_at     timestamptz not null default now()
);
alter table profiles add column if not exists area text;               -- one of the city's areas, null for its centre
alter table profiles add column if not exists street text not null default '';  -- flat, building and street

-- One table for every kind of token. Only the SHA-256 is stored, so a leaked database cannot be used to
-- log in as anyone.
create table if not exists access_tokens (
    token_hash text primary key,
    user_id    uuid not null references users(id) on delete cascade,
    kind       text not null,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null,
    revoked_at timestamptz
);
create index if not exists access_tokens_user on access_tokens (user_id);
alter table access_tokens add column if not exists client_id text;  -- the app that a login was for
alter table access_tokens drop constraint if exists access_tokens_kind_check;
alter table access_tokens add constraint access_tokens_kind_check
    check (kind in ('web', 'mcp', 'eval', 'app', 'refresh'));

-- Apps that send their users here to log in, such as Claude. They register themselves.
create table if not exists oauth_clients (
    id         text primary key,
    info       jsonb not null,                             -- its name, its addresses, its secret if it has one
    created_at timestamptz not null default now()
);

-- One login: from the moment an app sends the user here until it swaps its code for tokens.
create table if not exists oauth_logins (
    id         text primary key,                           -- in the address of the page that asks the user
    client_id  text not null references oauth_clients(id) on delete cascade,
    params     jsonb not null,                             -- where to go back to, and the PKCE challenge
    user_id    uuid references users(id) on delete cascade, -- who pressed Allow
    code_hash  text unique,                                -- the code that the app got after that
    expires_at timestamptz not null,
    used_at    timestamptz
);

-- Failed logins and token requests, used only for rate limiting.
create table if not exists attempts (
    bucket text not null,
    at     timestamptz not null default now()
);
create index if not exists attempts_bucket on attempts (bucket, at);

create table if not exists restaurants (
    id                 text primary key,
    name               text not null,
    city               text not null,
    cuisine            text not null,
    description        text not null,                     -- cleaned text, the only one the app reads
    had_instructions   boolean not null default false,    -- true if the original tried to instruct an AI
    lat                double precision not null,
    lng                double precision not null,
    rating             numeric(2, 1) not null,
    open_hours         text not null,
    is_open            boolean not null,
    price_band         smallint not null check (price_band between 1 and 4)
);
create index if not exists restaurants_city on restaurants (city);

-- Original restaurant text, kept apart for audit. No query in the app reads this table.
create table if not exists restaurant_raw_text (
    restaurant_id text primary key references restaurants(id) on delete cascade,
    description   text not null
);

create table if not exists dishes (
    id            text primary key,
    restaurant_id text not null references restaurants(id) on delete cascade,
    name          text not null,
    veg_type      text not null check (veg_type in ('veg', 'egg', 'nonveg')),
    jain_friendly boolean not null,
    spice_level   smallint not null check (spice_level between 0 and 5),  -- dataset README says 1-5, data has 0
    allergens     text[] not null default '{}',
    price         integer not null check (price > 0),
    prep_minutes  smallint not null check (prep_minutes > 0),
    rating        numeric(2, 1) not null
);
create index if not exists dishes_restaurant on dishes (restaurant_id);

-- One open cart per user, from one restaurant at a time.
create table if not exists carts (
    user_id         uuid primary key references users(id) on delete cascade,
    restaurant_id   text references restaurants(id),
    avoid_allergens text[] not null default '{}',         -- extra allergens named for this order only
    version         integer not null default 1,           -- goes up on every change; a preview is tied to one version
    updated_at      timestamptz not null default now()
);

create table if not exists cart_items (
    user_id  uuid not null references carts(user_id) on delete cascade,
    dish_id  text not null references dishes(id),
    added_by text not null default '',                    -- '' is the owner, otherwise a friend's name in a group order
    quantity integer not null check (quantity between 1 and 50),
    added_at timestamptz not null default now(),
    primary key (user_id, dish_id, added_by)
);

-- preview_order writes a row here. Its id is the only thing place_order accepts.
create table if not exists order_previews (
    confirmation_id text primary key,
    user_id         uuid not null references users(id) on delete cascade,
    cart_version    integer not null,
    total           integer not null,
    over_budget     boolean not null,
    created_at      timestamptz not null default now(),
    expires_at      timestamptz not null,
    asked_again_at  timestamptz,                          -- set when an order above the limit was sent back for a second yes
    used_at         timestamptz
);
create index if not exists order_previews_user on order_previews (user_id);

create table if not exists orders (
    id              text primary key,
    user_id         uuid not null references users(id) on delete cascade,
    restaurant_id   text not null references restaurants(id),
    confirmation_id text not null unique references order_previews(confirmation_id),  -- one confirmation, one order
    total           integer not null,
    prep_minutes    integer not null,
    travel_minutes  integer not null,
    address_line    text not null,
    placed_at       timestamptz not null default now(),
    skipped_seconds integer not null default 0,           -- "skip ahead" in the simulator
    cancelled_at    timestamptz
);
create index if not exists orders_user on orders (user_id, placed_at desc);

create table if not exists order_items (
    order_id   text not null references orders(id) on delete cascade,
    dish_id    text not null references dishes(id),
    added_by   text not null default '',
    name       text not null,
    unit_price integer not null,
    quantity   integer not null check (quantity > 0),
    primary key (order_id, dish_id, added_by)
);

-- Genie's memory of one chat: what was asked, what it is waiting for, what was said.
create table if not exists conversations (
    id         uuid primary key default gen_random_uuid(),
    user_id    uuid not null references users(id) on delete cascade,
    state      jsonb not null default '{}',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
create index if not exists conversations_user on conversations (user_id, updated_at desc);

create table if not exists messages (
    id              bigint generated always as identity primary key,
    conversation_id uuid not null references conversations(id) on delete cascade,
    role            text not null check (role in ('user', 'genie')),
    content         text not null,
    extra           jsonb not null default '{}',          -- tool trace and cards shown with the message
    created_at      timestamptz not null default now()
);
create index if not exists messages_conversation on messages (conversation_id, id);

-- A share link that lets friends add dishes to one cart. Stored hashed, like tokens.
create table if not exists group_links (
    code_hash  text primary key,
    user_id    uuid not null references users(id) on delete cascade,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null,
    closed_at  timestamptz
);
alter table group_links add column if not exists order_id text references orders(id);  -- set when the host orders, so friends can follow it
create index if not exists group_links_user on group_links (user_id);
