-- verificar_001.sql · prueba del Paso 1 del PLAN (base de datos)
-- Todo ocurre dentro de una transacción que termina en ROLLBACK: no deja datos.
-- Cada prueba espera un error concreto. Si el error NO ocurre, se aborta con fuerza.
--
-- Uso:  docker exec -i sbx-postgres psql -U "$POSTGRES_USER" -d ksasoft \
--         -v ON_ERROR_STOP=1 -f - < db/verificar_001.sql

BEGIN;

-- piezas base para las pruebas
INSERT INTO contacto (id, nombre, email, canal, canal_id, verificado)
VALUES ('01930000-0000-7000-8000-000000000001', 'Sin identificar',
        'prospecto@prueba.es', 'web', 'prueba-1', false);

INSERT INTO mensaje (id, canal, canal_msg_id, direccion, contacto_id, texto)
VALUES ('01930000-0000-7000-8000-000000000002', 'web', 'msg-1', 'entrada',
        '01930000-0000-7000-8000-000000000001', 'Hola, quería presupuesto para implantar algo');

-- 1 · tabla mensaje existe y admite una fila
DO $$
BEGIN
    IF (SELECT count(*) FROM mensaje WHERE id = '01930000-0000-7000-8000-000000000002') <> 1 THEN
        RAISE EXCEPTION 'FALLO 1: el mensaje no se insertó';
    END IF;
    RAISE NOTICE 'OK 1: mensaje insertado con id v7 y contacto asociado';
END $$;

-- 2 · reintento del canal (mismo canal + canal_msg_id) se rechaza
DO $$
BEGIN
    BEGIN
        INSERT INTO mensaje (canal, canal_msg_id, direccion, texto)
        VALUES ('web', 'msg-1', 'entrada', 'reintento del mismo mensaje');
        RAISE EXCEPTION 'FALLO 2: el duplicado de canal_msg_id se aceptó'
            USING ERRCODE = 'KSA01';
    EXCEPTION
        WHEN SQLSTATE 'KSA01' THEN RAISE;
        WHEN unique_violation THEN RAISE NOTICE 'OK 2: duplicado (canal, canal_msg_id) rechazado';
    END;
END $$;

-- 3 · nada se borra: DELETE bloqueado
DO $$
BEGIN
    BEGIN
        DELETE FROM contacto WHERE id = '01930000-0000-7000-8000-000000000001';
        RAISE EXCEPTION 'FALLO 3: se pudo borrar un contacto' USING ERRCODE = 'KSA02';
    EXCEPTION
        WHEN SQLSTATE 'KSA02' THEN RAISE;
        WHEN raise_exception THEN RAISE NOTICE 'OK 3: borrado bloqueado por disparador';
    END;
END $$;

-- 4 · el texto original del mensaje no se reescribe
DO $$
BEGIN
    BEGIN
        UPDATE mensaje SET texto = 'texto manipuladO'
        WHERE id = '01930000-0000-7000-8000-000000000002';
        RAISE EXCEPTION 'FALLO 4: se pudo reescribir el texto' USING ERRCODE = 'KSA03';
    EXCEPTION
        WHEN SQLSTATE 'KSA03' THEN RAISE;
        WHEN raise_exception THEN RAISE NOTICE 'OK 4: mensaje.texto inmutable';
    END;
END $$;

-- 5 · descartar un lead sin motivo se rechaza
DO $$
BEGIN
    BEGIN
        INSERT INTO lead (mensaje_id, contacto_id, origen, estado)
        VALUES ('01930000-0000-7000-8000-000000000002',
                '01930000-0000-7000-8000-000000000001', 'web', 'descartado');
        RAISE EXCEPTION 'FALLO 5: descarte sin motivo aceptado' USING ERRCODE = 'KSA04';
    EXCEPTION
        WHEN SQLSTATE 'KSA04' THEN RAISE;
        WHEN check_violation THEN RAISE NOTICE 'OK 5: descarte sin motivo rechazado';
    END;
END $$;

-- 6 · lead válido entra, con urgencia por defecto 'media'
INSERT INTO lead (id, mensaje_id, contacto_id, origen)
VALUES ('01930000-0000-7000-8000-000000000003',
        '01930000-0000-7000-8000-000000000002',
        '01930000-0000-7000-8000-000000000001', 'web');

DO $$
DECLARE u text;
BEGIN
    SELECT urgencia INTO u FROM lead WHERE id = '01930000-0000-7000-8000-000000000003';
    IF u <> 'media' THEN
        RAISE EXCEPTION 'FALLO 6: urgencia por defecto es % y debería ser media', u;
    END IF;
    RAISE NOTICE 'OK 6: lead creado con urgencia por defecto media';
END $$;

-- 7 · un envío sin aprobador se rechaza (la compuerta más importante)
DO $$
BEGIN
    BEGIN
        INSERT INTO envio (mensaje_id, destinatario, canal, aprobado_por, aprobado_en, exito)
        VALUES ('01930000-0000-7000-8000-000000000002', 'prospecto@prueba.es', 'email',
                NULL, now(), true);
        RAISE EXCEPTION 'FALLO 7: envío sin aprobador aceptado' USING ERRCODE = 'KSA05';
    EXCEPTION
        WHEN SQLSTATE 'KSA05' THEN RAISE;
        WHEN not_null_violation THEN RAISE NOTICE 'OK 7: envío sin aprobado_por rechazado';
    END;
END $$;

-- 8 · envio es inmutable
INSERT INTO envio (id, mensaje_id, destinatario, canal, aprobado_por, aprobado_en, exito)
VALUES ('01930000-0000-7000-8000-000000000004',
        '01930000-0000-7000-8000-000000000002', 'prospecto@prueba.es', 'email',
        '01930000-0000-7000-8000-000000000001', now(), true);

DO $$
BEGIN
    BEGIN
        UPDATE envio SET exito = false WHERE id = '01930000-0000-7000-8000-000000000004';
        RAISE EXCEPTION 'FALLO 8: se pudo modificar un envío' USING ERRCODE = 'KSA06';
    EXCEPTION
        WHEN SQLSTATE 'KSA06' THEN RAISE;
        WHEN raise_exception THEN RAISE NOTICE 'OK 8: envío inmutable';
    END;
END $$;

ROLLBACK;

-- comprobación final: la transacción no dejó nada
DO $$
DECLARE n bigint;
BEGIN
    SELECT count(*) INTO n FROM lead;
    IF n <> 0 THEN
        RAISE EXCEPTION 'FALLO: quedaron % leads tras el ROLLBACK', n;
    END IF;
    RAISE NOTICE 'OK 9: base limpia tras la prueba (0 leads)';
END $$;
