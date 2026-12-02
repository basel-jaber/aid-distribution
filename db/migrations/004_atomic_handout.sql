CREATE FUNCTION write_handout(
    p_key uuid,
    p_request_hash text,
    p_payload jsonb,
    p_conflict_event_id uuid
)
RETURNS TABLE (result_status integer, result_body jsonb)
LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    previous idempotency_keys%ROWTYPE;
    family text := p_payload->>'family_id';
    point text := p_payload->>'point_id';
    round_key text := p_payload->>'round_id';
    round_open boolean;
    family_exists boolean;
    point_exists boolean;
    receipt_id uuid;
    queued_event_id uuid;
    queued_event_type text;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_key::text, 4321));
    SELECT * INTO previous FROM idempotency_keys WHERE key = p_key;
    IF FOUND THEN
        IF previous.request_hash <> p_request_hash THEN
            RETURN QUERY SELECT 409, jsonb_build_object('reason', 'idempotency_key_reused');
            RETURN;
        END IF;
        result_status := CASE WHEN previous.status_code = 201 THEN 200 ELSE previous.status_code END;
        result_body := previous.response_body;
    ELSE
        SELECT rounds.is_open,
               EXISTS (SELECT 1 FROM families WHERE id = family),
               EXISTS (SELECT 1 FROM points WHERE id = point)
        INTO round_open, family_exists, point_exists
        FROM rounds
        WHERE id = round_key
        FOR SHARE;

        IF NOT FOUND THEN
            RETURN QUERY SELECT 422, jsonb_build_object('reason', 'unknown_round');
            RETURN;
        ELSIF NOT round_open AND p_conflict_event_id IS NULL THEN
            RETURN QUERY SELECT 422, jsonb_build_object('reason', 'round_closed');
            RETURN;
        ELSIF NOT family_exists THEN
            RETURN QUERY SELECT 422, jsonb_build_object('reason', 'unknown_family');
            RETURN;
        ELSIF NOT point_exists THEN
            RETURN QUERY SELECT 422, jsonb_build_object('reason', 'unknown_point');
            RETURN;
        END IF;

        INSERT INTO handouts (family_id, point_id, round_id, items, ts, local_seq)
        VALUES (family, point, round_key, p_payload->'items', (p_payload->>'ts')::timestamptz,
                (p_payload->>'local_seq')::bigint)
        ON CONFLICT (family_id, round_id) DO NOTHING
        RETURNING id INTO receipt_id;

        IF FOUND THEN
            result_status := 201;
            result_body := jsonb_build_object('handout_id', receipt_id);
            queued_event_id := gen_random_uuid();
            queued_event_type := 'handout.recorded';
        ELSE
            SELECT id INTO STRICT receipt_id
            FROM handouts
            WHERE family_id = family AND round_id = round_key;
            result_status := 409;
            result_body := jsonb_build_object('handout_id', receipt_id, 'reason', 'already_received');
        END IF;

        INSERT INTO idempotency_keys (key, request_hash, status_code, response_body)
        VALUES (p_key, p_request_hash, result_status, result_body);
    END IF;

    IF result_status = 409 AND p_conflict_event_id IS NOT NULL THEN
        queued_event_id := p_conflict_event_id;
        queued_event_type := 'handout.conflict';
    END IF;
    IF queued_event_id IS NOT NULL THEN
        INSERT INTO outbox (event_id, event_type, payload)
        VALUES (queued_event_id, queued_event_type,
                (p_payload - 'local_seq') || jsonb_build_object(
                    'event_id', queued_event_id, 'handout_id', result_body->>'handout_id'))
        ON CONFLICT (event_id) DO NOTHING;
    END IF;
    RETURN NEXT;
END;
$$;
