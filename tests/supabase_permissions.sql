begin;

insert into auth.users values
  ('00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-000000000002'),
  ('00000000-0000-0000-0000-000000000003');
insert into public.admin_users (user_id) values
  ('00000000-0000-0000-0000-000000000001'),
  ('00000000-0000-0000-0000-000000000003');
insert into public.projects (id, story_name) values ('episode', 'Test episode');
insert into public.project_assets (project_id, asset_type, name, storage_path)
values ('episode', 'frame', 'Existing frame', 'existing-private.png');
insert into public.episode_metrics (project_id, views) values ('episode', 20);
insert into public.style_reference_sources (id, source_name, source_text, source_sha256)
values (1, 'Sample', 'Private transcript', 'fixture');

-- Simulate a permissive policy/grant surviving an earlier installation.
create policy legacy_asset_access on public.project_assets for all to public
  using (true) with check (true);
grant select on public.project_assets to anon;
grant insert (user_id) on public.admin_users to authenticated;
create policy legacy_membership_insert on public.admin_users for insert to authenticated
  with check (true);

set local role anon;
select set_config('request.jwt.claim.sub', '', true);
do $$
begin
  assert not exists (select from public.project_assets), 'Anon must see no asset metadata';
  assert not exists (select from storage.objects where bucket_id = 'toonscripture-assets'),
    'Anon must see no private storage objects';
  assert exists (select from storage.objects where bucket_id = 'other'),
    'Unrelated storage policies must keep working';
  assert not has_table_privilege('anon', 'public.episode_metrics', 'SELECT'),
    'Anon must have no metrics grant';
  assert not has_function_privilege('anon', 'public.consume_ai_request()', 'EXECUTE'),
    'Anon must have no quota endpoint grant';
end
$$;
reset role;

set local role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-000000000002', true);
do $$
begin
  assert not exists (select user_id from public.admin_users), 'A non-admin must see no memberships';
  assert not exists (select from public.projects), 'A non-admin must see no projects';
  assert not exists (select from public.project_assets), 'A non-admin must see no asset metadata';
  assert not exists (select from public.episode_metrics), 'A non-admin must see no metrics';
  assert not exists (select from public.style_reference_sources), 'A non-admin must see no transcripts';
  assert not exists (select from storage.objects where bucket_id = 'toonscripture-assets'),
    'A non-admin must see no private storage objects';
  assert not public.consume_ai_request(), 'A non-admin must have no AI budget';
  begin
    insert into public.admin_users (user_id) values (auth.uid());
    raise exception 'Non-admin was able to grant themself access';
  exception when insufficient_privilege then null;
  end;
  begin
    insert into storage.objects values ('toonscripture-assets', 'unauthorized.png');
    raise exception 'Non-admin was able to upload a private asset';
  exception when insufficient_privilege then null;
  end;
end
$$;

select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-000000000001', true);
do $$
begin
  assert (select count(user_id) from public.admin_users) = 1, 'Admin should see only their membership';
  assert exists (select from public.projects where id = 'episode');
  assert exists (select from public.project_assets where project_id = 'episode');
  assert exists (select from public.episode_metrics where views = 20);
  assert exists (select from public.style_reference_sources where id = 1);
  assert exists (select from storage.objects where name = 'existing-private.png');
  update storage.buckets set public = true where id = 'toonscripture-assets';
  assert not found, 'App clients must not make the bucket public';
  assert exists (select from storage.buckets where id = 'toonscripture-assets' and not public);
  insert into storage.objects values ('toonscripture-assets', 'new-frame.png');
  update public.projects set style_brief_json = '{"status":"ready"}' where id = 'episode';
  assert found;
  insert into public.episode_metrics (project_id, views) values ('episode', 30);
  for i in 1..250 loop
    assert public.consume_ai_request(), 'Admin quota should allow up to 250 requests';
  end loop;
  assert not public.consume_ai_request(), 'Admin quota must deny request 251';
end
$$;

select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-000000000003', true);
do $$
begin
  assert public.consume_ai_request(), 'Each admin must have an independent quota';
end
$$;
reset role;

delete from public.admin_users where user_id = '00000000-0000-0000-0000-000000000001';
set local role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-000000000001', true);
do $$
begin
  assert not exists (select from public.projects), 'A revoked admin must lose access immediately';
  assert not public.consume_ai_request(), 'A revoked admin must lose AI access immediately';
end
$$;

rollback;
