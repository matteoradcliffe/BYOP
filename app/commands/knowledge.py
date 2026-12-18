from __future__ import annotations

import argparse
import json
import sqlite3
import sys

from app.application.bootstrap import create_command_service
from app.application.commands import PersonalOpsCommandService
from app.core.actors import ActorContext, AuthorizationError
from app.core.config import AppSettings
from app.core.logging import configure_logging
from app.modules.knowledge.ingestion import KnowledgeIngestionError
from app.modules.knowledge.models import DocumentType, Sensitivity
from app.modules.knowledge.presentation import (
    render_answer,
    render_document,
    render_documents,
    render_export,
    render_ingestion,
    render_overview,
    render_reindex,
    render_search,
    render_stories,
    render_story_created,
)


KNOWLEDGE_COMMANDS = frozenset({"knowledge"})


def register_knowledge_commands(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("knowledge", help="Manage and query the private Personal Knowledge Base")
    sections = parser.add_subparsers(dest="knowledge_section")

    documents = sections.add_parser("documents", help="List Knowledge documents")
    documents.add_argument("--all", action="store_true", help="Include inactive/superseded versions")
    ingest = sections.add_parser("ingest", help="Explicitly ingest one safe local .txt or .md file")
    ingest.add_argument("path")
    ingest.add_argument("--type", choices=[item.value for item in DocumentType], default=DocumentType.OTHER.value)
    ingest.add_argument("--title")
    ingest.add_argument("--sensitivity", choices=[item.value for item in Sensitivity])

    search = sections.add_parser("search", help="Search stored evidence")
    search.add_argument("query")
    search.add_argument("--mode", choices=("lexical", "semantic", "hybrid"), default="hybrid")
    search.add_argument("--type", choices=[item.value for item in DocumentType])
    search.add_argument("--debug", action="store_true", help="Show local retrieval ranks and IDs")
    ask = sections.add_parser("ask", help="Answer only from retrieved evidence")
    ask.add_argument("query")
    ask.add_argument("--type", choices=[item.value for item in DocumentType])
    project = sections.add_parser("project", help="Retrieve evidence for one project")
    project.add_argument("name")
    interview = sections.add_parser("interview", help="Prepare evidence-grounded interview talking points")
    interview.add_argument("topic")
    interview.add_argument("--application-id", type=_positive_id)

    document = sections.add_parser("document", help="Inspect, activate, deactivate, or delete a local record")
    document_actions = document.add_subparsers(dest="knowledge_action", required=True)
    for action in ("show", "activate", "deactivate", "delete"):
        command = document_actions.add_parser(action)
        command.add_argument("document_id", type=_positive_id)

    reindex = sections.add_parser("reindex", help="Explicitly rebuild local embeddings")
    reindex.add_argument("--document-id", type=_positive_id)
    sections.add_parser("export", help="Print metadata only; raw full text is excluded")
    sections.add_parser("stories", help="List evidence-backed interview stories")

    story = sections.add_parser("story", help="Retrieve or create a structured interview story")
    story_actions = story.add_subparsers(dest="knowledge_action", required=True)
    show = story_actions.add_parser("show")
    show.add_argument("theme")
    add = story_actions.add_parser("add")
    add.add_argument("--title", required=True)
    add.add_argument("--theme", action="append", required=True)
    add.add_argument("--evidence", nargs="+", type=_positive_id, required=True)
    add.add_argument("--situation")
    add.add_argument("--task")
    add.add_argument("--action")
    add.add_argument("--result")
    add.add_argument("--reviewed", action="store_true")


def run_knowledge_command(args: argparse.Namespace, service: PersonalOpsCommandService | None = None) -> int:
    try:
        if service is None:
            settings = AppSettings.from_sources()
            configure_logging(settings)
            commands = create_command_service(app_settings=settings)
        else:
            commands = service
        knowledge = getattr(commands, "knowledge_service", None)
        if knowledge is None:
            raise ValueError("The Knowledge module is disabled")
        actor = ActorContext.local_cli()
        section = getattr(args, "knowledge_section", None)
        if section is None:
            response = render_overview(knowledge.documents(actor, include_inactive=True), knowledge.stories(actor))
        elif section == "documents":
            response = render_documents(knowledge.documents(actor, include_inactive=args.all))
        elif section == "ingest":
            response = render_ingestion(
                knowledge.ingest_file(
                    actor,
                    args.path,
                    document_type=args.type,
                    title=args.title,
                    sensitivity=args.sensitivity,
                )
            )
        elif section == "search":
            filters = None if args.type is None else (DocumentType(args.type),)
            response = render_search(
                args.query,
                knowledge.search(actor, args.query, mode=args.mode, document_types=filters),
                debug=args.debug,
            )
        elif section == "ask":
            filters = None if args.type is None else (DocumentType(args.type),)
            response = render_answer(knowledge.ask(actor, args.query, document_types=filters))
        elif section == "project":
            response = render_answer(knowledge.project(actor, args.name), title="Project Evidence")
        elif section == "interview":
            enricher = getattr(commands, "career_knowledge_enricher", None)
            answer = (
                knowledge.interview(actor, args.topic)
                if enricher is None
                else enricher.prepare(actor, args.topic, application_id=args.application_id)
            )
            response = render_answer(answer, title="Interview Preparation")
        elif section == "document":
            if args.knowledge_action == "show":
                response = render_document(knowledge.document(actor, args.document_id))
            elif args.knowledge_action == "activate":
                response = render_document(knowledge.activate_document(actor, args.document_id))
            elif args.knowledge_action == "deactivate":
                response = render_document(knowledge.deactivate_document(actor, args.document_id))
            else:
                knowledge.delete_document(actor, args.document_id)
                response = render_documents(knowledge.documents(actor, include_inactive=True))
        elif section == "reindex":
            response = render_reindex(knowledge.reindex(actor, args.document_id))
        elif section == "export":
            response = render_export(knowledge.export_metadata(actor))
        elif section == "stories":
            response = render_stories(knowledge.stories(actor))
        elif section == "story" and args.knowledge_action == "show":
            response = render_answer(knowledge.story(actor, args.theme), title="Interview Story")
        elif section == "story":
            response = render_story_created(
                knowledge.create_story(
                    actor,
                    title=args.title,
                    themes=tuple(args.theme),
                    evidence_chunk_ids=tuple(args.evidence),
                    situation=args.situation,
                    task=args.task,
                    action=args.action,
                    result=args.result,
                    reviewed=args.reviewed,
                )
            )
        else:
            raise ValueError("Unknown Knowledge command")
    except (AuthorizationError, KnowledgeIngestionError, LookupError, ValueError, OSError, sqlite3.Error, json.JSONDecodeError) as exc:
        print(f"Knowledge error: {exc}", file=sys.stderr)
        return 2
    print(response.as_text())
    return 0


def _positive_id(value: str) -> int:
    try:
        item = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("ID must be a positive integer") from exc
    if item < 1:
        raise argparse.ArgumentTypeError("ID must be a positive integer")
    return item


__all__ = ["KNOWLEDGE_COMMANDS", "register_knowledge_commands", "run_knowledge_command"]
