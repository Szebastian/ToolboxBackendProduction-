-- Toolbox Patagonia · Motor de reglas de búsqueda
-- Ejecutar en el SQL Editor de Supabase (el backend no aplica DDL automáticamente).
-- Principio: NO duplicar tablas existentes.
--   parts              -> catalog_parts        (YA EXISTE)
--   part_codes         -> oem_part_numbers     (YA EXISTE)
--   part_images        -> catalog_part_photos  (YA EXISTE)
--   part_categories    -> part_categories      (YA EXISTE)
--   part_subcategories -> part_subcategories   (YA EXISTE)
-- Solo se crean las estructuras que hoy no existen.

-- ── Sinónimos configurables (etapa 3) ───────────────────────────────────────
create table if not exists public.part_synonyms (
  id            uuid primary key default gen_random_uuid(),
  term          text not null,
  canonical     text not null,
  category_slug text,
  context       text[] not null default '{}',
  active        boolean not null default true,
  source        text not null default 'seed',
  created_at    timestamptz not null default now(),
  unique (term, canonical)
);
create index if not exists idx_part_synonyms_term on public.part_synonyms (lower(term));

-- ── Marcas (etapa 5) ────────────────────────────────────────────────────────
create table if not exists public.part_brands (
  id         uuid primary key default gen_random_uuid(),
  name       text not null unique,
  normalized text not null,
  active     boolean not null default true,
  created_at timestamptz not null default now()
);

-- ── Equivalencias entre códigos (etapa 5, validación humana) ────────────────
create table if not exists public.part_equivalences (
  id            uuid primary key default gen_random_uuid(),
  code_a        text not null,
  code_b        text not null,
  brand         text,
  validated_by  uuid,
  validated_at  timestamptz,
  created_at    timestamptz not null default now(),
  unique (code_a, code_b, brand)
);

-- ── Compatibilidad comprobada vehículo↔repuesto ────────────────────────────
-- Solo se carga con evidencia: ficha del comercio, validación o VIN resuelto.
create table if not exists public.vehicle_part_compatibility (
  id                  uuid primary key default gen_random_uuid(),
  catalog_part_id     uuid not null references public.catalog_parts(id) on delete cascade,
  vehicle_id          uuid references public.vehicles(id) on delete cascade,
  vin                 text,
  evidence            text not null check (evidence in ('vendor_spec','validated','vin_decoded')),
  validated_by        uuid,
  created_at          timestamptz not null default now()
);
create index if not exists idx_vehicle_part_compat_part on public.vehicle_part_compatibility (catalog_part_id);
create index if not exists idx_vehicle_part_compat_vin on public.vehicle_part_compatibility (vin);

-- ── Clasificación de imágenes (solicitud / oferta / catálogo / pendiente) ───
-- Las fotos siguen viviendo en catalog_part_photos y en el bucket part-photos.
create table if not exists public.image_part_matches (
  id               uuid primary key default gen_random_uuid(),
  image_url        text not null,
  image_kind       text not null check (image_kind in ('request','offer','catalog','pending_validation')),
  catalog_part_id  uuid references public.catalog_parts(id) on delete set null,
  parts_request_id uuid references public.parts_requests(id) on delete set null,
  quote_id         uuid references public.vendor_quotes(id) on delete set null,
  proposed_term    text,
  validated_by     uuid,
  validated_at     timestamptz,
  created_at       timestamptz not null default now()
);
create index if not exists idx_image_part_matches_kind on public.image_part_matches (image_kind);

-- ── Historial y análisis de búsquedas ───────────────────────────────────────
create table if not exists public.search_history (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid,
  query_original   text not null,
  query_normalizada text not null,
  user_type        text not null default 'buyer' check (user_type in ('buyer','mechanic')),
  vin              text,
  vehicle_id       uuid,
  result_count     integer not null default 0,
  confidence_state text,
  created_at       timestamptz not null default now()
);
create index if not exists idx_search_history_query on public.search_history (lower(query_normalizada), created_at desc);

create table if not exists public.search_analysis (
  id                uuid primary key default gen_random_uuid(),
  search_history_id uuid references public.search_history(id) on delete cascade,
  query_normalizada text not null,
  analysis          jsonb not null default '{}'::jsonb,
  confidence        jsonb not null default '{}'::jsonb,
  ai_used           boolean not null default false,
  ai_model          text,
  created_at        timestamptz not null default now()
);

-- ── Extensiones ADDITIVAS de tablas existentes (seguras si ya están) ────────
alter table public.catalog_part_photos
  add column if not exists image_kind text not null default 'catalog';
alter table public.oem_part_numbers
  add column if not exists code_type text not null default 'oem';

-- RLS: el backend usa service_role (bypass). No se crean policies públicas:
-- el conocimiento validado no debe poder escribirse desde el cliente.
alter table public.part_synonyms enable row level security;
alter table public.part_brands enable row level security;
alter table public.part_equivalences enable row level security;
alter table public.vehicle_part_compatibility enable row level security;
alter table public.image_part_matches enable row level security;
alter table public.search_history enable row level security;
alter table public.search_analysis enable row level security;
