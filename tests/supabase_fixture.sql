-- Minimal Supabase roles and schemas for policy tests in disposable PostgreSQL.
create role anon nologin;
create role authenticated nologin;
create role service_role nologin bypassrls;

create schema auth;
create table auth.users (id uuid primary key);
create function auth.uid() returns uuid language sql stable
as $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
grant usage on schema auth to anon, authenticated;

create schema storage;
create table storage.buckets (
  id text primary key,
  name text not null,
  public boolean not null default false
);
create table storage.objects (
  bucket_id text not null references storage.buckets (id),
  name text not null,
  primary key (bucket_id, name)
);
alter table storage.buckets enable row level security;
alter table storage.objects enable row level security;
grant usage on schema storage to anon, authenticated;
grant select, insert, update, delete on storage.objects, storage.buckets to anon, authenticated;

-- Legacy policies illustrate how permissive policies combine with new ones.
create policy legacy_storage_access on storage.objects for all to public
  using (true) with check (true);
create policy legacy_bucket_access on storage.buckets for all to public
  using (true) with check (true);
insert into storage.buckets values
  ('toonscripture-assets', 'toonscripture-assets', true), ('other', 'other', false);
insert into storage.objects values
  ('toonscripture-assets', 'existing-private.png'), ('other', 'unrelated.png');
