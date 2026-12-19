-- Completion consumer contract 2.0: consumers are separate programs that poll
-- the core with a bearer token, registered by a manager like a release source.
-- Consumers recorded by an in-process Python install keep their deliveries and
-- event types; they have no token until a manager rotates one. A consumer
-- without a label shows its name.

ALTER TABLE public.consumer
    ADD COLUMN label character varying(80),
    ADD COLUMN enabled boolean DEFAULT true NOT NULL,
    ADD COLUMN token_hash character varying(64),
    ADD COLUMN created_by_id bigint,
    ADD COLUMN last_poll_at timestamp with time zone;

ALTER TABLE ONLY public.consumer
    ADD CONSTRAINT uq_consumer_token_hash UNIQUE (token_hash);

ALTER TABLE ONLY public.consumer
    ADD CONSTRAINT fk_consumer_created_by_id_app_user FOREIGN KEY (created_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

-- Handing out due deliveries of one consumer, oldest first.
CREATE INDEX ix_outbox_delivery_consumer_due ON public.outbox_delivery USING btree (consumer, next_attempt_at) WHERE ((status)::text = 'pending'::text);
