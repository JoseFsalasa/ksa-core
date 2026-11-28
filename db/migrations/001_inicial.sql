-- 001_inicial.sql · corte vertical de KsaSoftAI
-- Base: ksasoft (Postgres 15 del OptiPlex), separada del sandbox.
-- Fuente: ksa-docs/10-producto/DICCIONARIO-DATOS.md v1 (2026-11-28).
--
-- Cuatro tablas: contacto, mensaje, lead, envio.
-- Reglas que se hacen cumplir en la base, no solo en el código:
--   · nada se borra: DELETE bloqueado por trigger en contacto, mensaje y lead
--   · el texto original de un mensaje no se reescribe nunca
--   · envio es auditoría: no se actualiza ni se borra
--   · (canal, canal_msg_id) único  -> un reintento del canal no duplica
--   · (canal, canal_id) único      -> no hay dos contactos con la misma identidad de canal
--   · descartar un lead exige motivo_descarte
--
-- Nota sobre uuid: se usa v7 generado por la aplicación (ordenable por tiempo).
-- gen_random_uuid() queda como red de seguridad para inserciones manuales.

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- contacto
-- ---------------------------------------------------------------------------
CREATE TABLE contacto (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    cliente_id     uuid,                      -- fk a cliente (fase 2, aún no existe)
    nombre         text NOT NULL CHECK (length(btrim(nombre)) > 0),
    rol            text,
    telefono       text CHECK (telefono IS NULL OR telefono ~ '^\+[1-9][0-9]{6,14}$'),
    email          text CHECK (email IS NULL OR email = lower(email)),
    canal          text NOT NULL CHECK (canal IN ('web', 'telegram', 'email', 'whatsapp')),
    canal_id       text,
    verificado     boolean NOT NULL DEFAULT false,
    notas          text,
    estado         text NOT NULL DEFAULT 'activo' CHECK (estado IN ('activo', 'archivado')),
    creado_en      timestamptz NOT NULL DEFAULT now(),
    actualizado_en timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT contacto_identidad_unica UNIQUE (canal, canal_id),
    CONSTRAINT contacto_algun_contacto  CHECK (email IS NOT NULL OR telefono IS NOT NULL)
);

CREATE INDEX contacto_email_idx  ON contacto (lower(email)) WHERE email IS NOT NULL;
CREATE INDEX contacto_canal_idx  ON contacto (canal, canal_id);

-- ---------------------------------------------------------------------------
-- mensaje: se crea antes que cualquier otra entidad
-- ---------------------------------------------------------------------------
CREATE TABLE mensaje (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    canal         text NOT NULL CHECK (canal IN ('web', 'telegram', 'email', 'whatsapp')),
    canal_msg_id  text,
    direccion     text NOT NULL CHECK (direccion IN ('entrada', 'salida')),
    contacto_id   uuid REFERENCES contacto (id),
    expediente_id uuid,                       -- fk a expediente (fase 2)
    texto         text NOT NULL CHECK (length(btrim(texto)) > 0),
    transcripcion text,
    adjuntos      jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(adjuntos) = 'array'),
    intencion     text CHECK (intencion IN ('estado', 'cita', 'entrega', 'otro')),
    procesado_en  timestamptz,
    creado_en     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT mensaje_idempotente UNIQUE (canal, canal_msg_id)
);

CREATE INDEX mensaje_contacto_idx ON mensaje (contacto_id, creado_en DESC);
CREATE INDEX mensaje_pendiente_idx ON mensaje (creado_en) WHERE procesado_en IS NULL;

-- ---------------------------------------------------------------------------
-- lead
-- ---------------------------------------------------------------------------
CREATE TABLE lead (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    mensaje_id      uuid NOT NULL REFERENCES mensaje (id),
    contacto_id     uuid NOT NULL REFERENCES contacto (id),
    cliente_id      uuid,
    origen          text NOT NULL,
    categoria       text,
    urgencia        text NOT NULL DEFAULT 'media' CHECK (urgencia IN ('baja', 'media', 'alta')),
    resumen         text CHECK (resumen IS NULL OR length(resumen) <= 200),
    score           int CHECK (score IS NULL OR score BETWEEN 0 AND 100),
    estado          text NOT NULL DEFAULT 'nuevo'
                    CHECK (estado IN ('nuevo', 'calificado', 'propuesta', 'negociacion',
                                      'cerrado', 'descartado')),
    responsable_id  uuid,
    motivo_descarte text,
    creado_en       timestamptz NOT NULL DEFAULT now(),
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT lead_mensaje_unico UNIQUE (mensaje_id),
    CONSTRAINT lead_descarte_con_motivo
        CHECK (estado <> 'descartado' OR motivo_descarte IS NOT NULL)
);

CREATE INDEX lead_estado_idx      ON lead (estado, creado_en DESC);
CREATE INDEX lead_responsable_idx ON lead (responsable_id) WHERE responsable_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- envio (auditoría de todo lo que sale)
-- ---------------------------------------------------------------------------
CREATE TABLE envio (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    mensaje_id    uuid NOT NULL REFERENCES mensaje (id),
    documento_id  uuid,
    destinatario  text NOT NULL CHECK (length(btrim(destinatario)) > 0),
    canal         text NOT NULL,
    aprobado_por  uuid NOT NULL,              -- sin esto no hay envío
    aprobado_en   timestamptz NOT NULL,
    exito         boolean NOT NULL,
    error         text,
    creado_en     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX envio_mensaje_idx ON envio (mensaje_id, creado_en DESC);
CREATE INDEX envio_fecha_idx   ON envio (creado_en DESC);

-- ---------------------------------------------------------------------------
-- disparadores: reglas que no dependen de que el código se acuerde
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION tocar_actualizado_en() RETURNS trigger AS $$
BEGIN
    NEW.actualizado_en := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER contacto_actualizado BEFORE UPDATE ON contacto
    FOR EACH ROW EXECUTE FUNCTION tocar_actualizado_en();
CREATE TRIGGER lead_actualizado BEFORE UPDATE ON lead
    FOR EACH ROW EXECUTE FUNCTION tocar_actualizado_en();

-- nada se borra
CREATE OR REPLACE FUNCTION prohibir_borrado() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'nada se borra: usa estado = archivado (tabla %)', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER contacto_sin_borrado BEFORE DELETE ON contacto
    FOR EACH ROW EXECUTE FUNCTION prohibir_borrado();
CREATE TRIGGER mensaje_sin_borrado BEFORE DELETE ON mensaje
    FOR EACH ROW EXECUTE FUNCTION prohibir_borrado();
CREATE TRIGGER lead_sin_borrado BEFORE DELETE ON lead
    FOR EACH ROW EXECUTE FUNCTION prohibir_borrado();

-- el texto original no se reescribe
CREATE OR REPLACE FUNCTION mensaje_texto_inmutable() RETURNS trigger AS $$
BEGIN
    IF NEW.texto IS DISTINCT FROM OLD.texto THEN
        RAISE EXCEPTION 'mensaje.texto es inmutable: la interpretación va en intencion';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER mensaje_texto_no_se_toca BEFORE UPDATE ON mensaje
    FOR EACH ROW EXECUTE FUNCTION mensaje_texto_inmutable();

-- envio es auditoría: inmutable
CREATE OR REPLACE FUNCTION envio_inmutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'envio es auditoría: no se actualiza ni se borra';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER envio_sin_cambios BEFORE UPDATE OR DELETE ON envio
    FOR EACH ROW EXECUTE FUNCTION envio_inmutable();

COMMIT;
