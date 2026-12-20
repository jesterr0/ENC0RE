-- Completion consumers report their own health and send their warnings and
-- errors, as release sources do: a status row or a log entry belongs to a
-- source or to a consumer, and goes when its owner is deleted.

ALTER TABLE public.extension_status
    ALTER COLUMN source_id DROP NOT NULL,
    ADD COLUMN consumer character varying(64);

ALTER TABLE ONLY public.extension_status
    ADD CONSTRAINT fk_extension_status_consumer_consumer FOREIGN KEY (consumer) REFERENCES public.consumer(name) ON DELETE CASCADE;

ALTER TABLE ONLY public.extension_status
    ADD CONSTRAINT uq_extension_status_consumer_key UNIQUE (consumer, key);

ALTER TABLE public.extension_status
    ADD CONSTRAINT ck_extension_status_owner CHECK (((source_id IS NULL) <> (consumer IS NULL)));

ALTER TABLE public.log_entry
    ADD COLUMN consumer character varying(64);

ALTER TABLE ONLY public.log_entry
    ADD CONSTRAINT fk_log_entry_consumer_consumer FOREIGN KEY (consumer) REFERENCES public.consumer(name) ON DELETE CASCADE;
