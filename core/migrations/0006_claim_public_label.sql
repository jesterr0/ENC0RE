-- A short free text on a claim that every member sees ("REPACK"). It is for
-- people only: matching never reads it.

ALTER TABLE public.claim ADD COLUMN public_label text
    CONSTRAINT ck_claim_public_label CHECK (char_length(public_label) BETWEEN 1 AND 40);
