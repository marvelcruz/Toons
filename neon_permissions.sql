-- Create the LOGIN role toons_app without superuser, inheritance, role
-- creation, or schema ownership before applying these runtime grants.
begin;
grant usage on schema public, toons_private to toons_app;

grant select, insert on public.projects, public.catalog_people,
  public.catalog_series, public.catalog_stories, public.catalog_story_people,
  public.catalog_episodes, public.project_catalog_links, public.references_library,
  public.project_assets, public.episode_metrics, public.style_reference_sources,
  public.ai_usage_events to toons_app;

grant update on public.projects, public.catalog_people, public.catalog_series,
  public.catalog_stories, public.catalog_story_people, public.catalog_episodes,
  public.project_catalog_links, public.references_library, public.style_reference_sources
  to toons_app;
grant delete on public.catalog_story_people, public.catalog_episodes to toons_app;
grant usage on sequence public.references_library_id_seq, public.ai_usage_events_id_seq to toons_app;

grant select on toons_private.migration_check to toons_app;
grant select, insert, update on toons_private.ai_request_budgets to toons_app;
commit;
