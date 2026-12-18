from __future__ import annotations

import sqlite3

from app.core.migrations import Migration


def _upgrade(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS knowledge_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            document_type TEXT NOT NULL CHECK (document_type IN (
                'resume', 'internship', 'project', 'leadership', 'certification',
                'coursework', 'accomplishment', 'interview_story', 'portfolio',
                'interview_notes', 'general_notes', 'other'
            )),
            source_type TEXT NOT NULL CHECK (source_type IN (
                'local_file', 'manually_entered', 'future_email_attachment',
                'future_connector', 'generated_fixture'
            )),
            source_reference TEXT,
            original_filename TEXT,
            lineage_key TEXT NOT NULL,
            content_hash TEXT NOT NULL UNIQUE,
            version INTEGER NOT NULL CHECK (version > 0),
            supersedes_document_id INTEGER,
            sensitivity TEXT NOT NULL CHECK (sensitivity IN ('normal', 'personal', 'sensitive')),
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
            ingested_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            chunker_version TEXT NOT NULL,
            chunker_config_json TEXT NOT NULL,
            FOREIGN KEY (supersedes_document_id) REFERENCES knowledge_documents(id) ON DELETE SET NULL,
            UNIQUE (lineage_key, version)
        );

        CREATE TABLE IF NOT EXISTS knowledge_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL,
            chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
            text TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            character_count INTEGER NOT NULL CHECK (character_count >= 0),
            token_count INTEGER NOT NULL CHECK (token_count >= 0),
            section_heading TEXT,
            source_locator TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (document_id) REFERENCES knowledge_documents(id) ON DELETE CASCADE,
            UNIQUE (document_id, chunk_index)
        );

        CREATE TABLE IF NOT EXISTS knowledge_embeddings (
            chunk_id INTEGER PRIMARY KEY,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            dimensions INTEGER NOT NULL CHECK (dimensions > 0),
            provider_version TEXT NOT NULL,
            vector_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (chunk_id) REFERENCES knowledge_chunks(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS knowledge_index_metadata (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            chunker_version TEXT NOT NULL,
            chunker_config_json TEXT NOT NULL,
            embedding_provider TEXT NOT NULL,
            embedding_model TEXT NOT NULL,
            embedding_dimensions INTEGER NOT NULL CHECK (embedding_dimensions > 0),
            embedding_version TEXT NOT NULL,
            indexed_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS knowledge_stories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            situation TEXT,
            task TEXT,
            action TEXT,
            result TEXT,
            themes_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'reviewed', 'inactive')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS knowledge_story_evidence (
            story_id INTEGER NOT NULL,
            chunk_id INTEGER NOT NULL,
            field_name TEXT NOT NULL CHECK (field_name IN ('situation', 'task', 'action', 'result', 'general')),
            created_at TEXT NOT NULL,
            PRIMARY KEY (story_id, chunk_id, field_name),
            FOREIGN KEY (story_id) REFERENCES knowledge_stories(id) ON DELETE CASCADE,
            FOREIGN KEY (chunk_id) REFERENCES knowledge_chunks(id) ON DELETE RESTRICT
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(
            text,
            section_heading,
            content='knowledge_chunks',
            content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        );

        CREATE TRIGGER IF NOT EXISTS knowledge_chunks_ai AFTER INSERT ON knowledge_chunks BEGIN
            INSERT INTO knowledge_chunks_fts(rowid, text, section_heading)
            VALUES (new.id, new.text, coalesce(new.section_heading, ''));
        END;
        CREATE TRIGGER IF NOT EXISTS knowledge_chunks_ad AFTER DELETE ON knowledge_chunks BEGIN
            INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, text, section_heading)
            VALUES ('delete', old.id, old.text, coalesce(old.section_heading, ''));
        END;
        CREATE TRIGGER IF NOT EXISTS knowledge_chunks_au AFTER UPDATE ON knowledge_chunks BEGIN
            INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, text, section_heading)
            VALUES ('delete', old.id, old.text, coalesce(old.section_heading, ''));
            INSERT INTO knowledge_chunks_fts(rowid, text, section_heading)
            VALUES (new.id, new.text, coalesce(new.section_heading, ''));
        END;

        CREATE INDEX IF NOT EXISTS idx_knowledge_documents_status_type
            ON knowledge_documents(status, document_type, sensitivity, version);
        CREATE INDEX IF NOT EXISTS idx_knowledge_documents_lineage
            ON knowledge_documents(lineage_key, version DESC);
        CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_document
            ON knowledge_chunks(document_id, chunk_index);
        CREATE INDEX IF NOT EXISTS idx_knowledge_embeddings_compatibility
            ON knowledge_embeddings(provider, model, dimensions, provider_version);
        CREATE INDEX IF NOT EXISTS idx_knowledge_stories_status
            ON knowledge_stories(status, title COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS idx_knowledge_story_evidence_chunk
            ON knowledge_story_evidence(chunk_id, story_id);
        """
    )


PERSONAL_KNOWLEDGE_CORE_MIGRATION = Migration(
    version=7,
    name="personal_knowledge_core",
    upgrade=_upgrade,
)


__all__ = ["PERSONAL_KNOWLEDGE_CORE_MIGRATION"]
