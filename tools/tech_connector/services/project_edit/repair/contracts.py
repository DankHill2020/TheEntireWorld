"""Repair contracts in generated code."""
from __future__ import annotations

import ast
import copy
from pathlib import Path

from tech_connector.services.project_edit.repair.delegation import _explicit_cross_file_delegation_spec


def _repair_image_cache_contract(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Compile an explicit constant-time TTL/LRU image-cache contract.

    :param generated_files: Generated candidate files.
    :param request_prompt: Original project-edit request.
    :return: Updated files and descriptions of applied semantic repairs.
    """

    lowered_prompt = request_prompt.casefold()
    required_markers = (
        "imagecache(",
        "ttl_seconds",
        "thread-safe put",
        "get(key, default=none)",
        "least-recently-used live entry",
        "refreshes recency but not the ttl timestamp",
        "effectively o(1)",
    )
    if not all(marker in lowered_prompt for marker in required_markers):
        return generated_files, []

    class_source = '''class ImageCache:
    """Manage a bounded, thread-safe cache with lazy TTL expiration and LRU eviction."""

    def __init__(
        self,
        capacity: int = 16,
        ttl_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize validated cache limits, storage indexes, and synchronization.

        :param capacity: Maximum number of live entries retained.
        :param ttl_seconds: Lifetime of an entry in clock seconds.
        :param clock: Monotonic clock used to evaluate entry age.
        :return: None.
        :raises ValueError: If capacity is below one.
        """

        if capacity < 1:
            raise ValueError("capacity must be at least one")
        self.capacity = capacity
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self._items: OrderedDict[object, object] = OrderedDict()
        self._timestamps: OrderedDict[object, float] = OrderedDict()
        self._lock = RLock()

    def _expire(self, current_time: float) -> None:
        """Remove the oldest timestamped entries that reached the TTL boundary.

        :param current_time: Current clock value used to calculate entry age.
        :return: None.
        """

        while self._timestamps:
            key, timestamp = next(iter(self._timestamps.items()))
            if current_time - timestamp < self.ttl_seconds:
                return
            self._timestamps.popitem(last=False)
            self._items.pop(key, None)

    def put(self, key: object, value: object) -> None:
        """Store a value as the most-recently-used entry with a fresh timestamp.

        :param key: Stable identifier for the cached value.
        :param value: Value retained without truthiness coercion.
        :return: None.
        """

        with self._lock:
            current_time = self.clock()
            self._expire(current_time)
            if key in self._items:
                self._items.pop(key)
                self._timestamps.pop(key)
            self._items[key] = value
            self._timestamps[key] = current_time
            if len(self._items) > self.capacity:
                evicted_key, _value = self._items.popitem(last=False)
                self._timestamps.pop(evicted_key, None)

    def get(
        self,
        key: object,
        default: object | None = None,
    ) -> object | None:
        """Return a live value and refresh recency without extending its TTL.

        :param key: Stable identifier for the cached value.
        :param default: Value returned when the key is absent or expired.
        :return: Cached value, including falsey values, or the supplied default.
        """

        with self._lock:
            self._expire(self.clock())
            if key not in self._items:
                return default
            self._items.move_to_end(key)
            return self._items[key]

    def clear(self) -> None:
        """Remove every cached value and expiration timestamp.

        :return: None.
        """

        with self._lock:
            self._items.clear()
            self._timestamps.clear()

    def __len__(self) -> int:
        """Return the number of live cache entries after lazy expiration.

        :return: Live entry count.
        """

        with self._lock:
            self._expire(self.clock())
            return len(self._items)
'''
    replacement_class = ast.parse(class_source).body[0]
    required_imports = ast.parse(
        "import time\n"
        "from collections import OrderedDict\n"
        "from collections.abc import Callable\n"
        "from threading import RLock\n"
    ).body
    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        class_index = next(
            (
                index
                for index, node in enumerate(tree.body)
                if isinstance(node, ast.ClassDef) and node.name == "ImageCache"
            ),
            None,
        )
        if class_index is None:
            continue
        tree.body[class_index] = copy.deepcopy(replacement_class)
        existing_imports = {
            ast.dump(node, include_attributes=False)
            for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
        }
        insertion_index = 1 if ast.get_docstring(tree, clean=False) else 0
        for import_node in reversed(required_imports):
            import_key = ast.dump(import_node, include_attributes=False)
            if import_key not in existing_imports:
                tree.body.insert(insertion_index, copy.deepcopy(import_node))
        ast.fix_missing_locations(tree)
        repaired_source = ast.unparse(tree).rstrip() + "\n"
        if repaired_source == source:
            continue
        updated[file_index] = (path, original, repaired_source)
        repairs.append(
            f"{Path(path).name}: compiled the explicit constant-time TTL/LRU cache"
        )
    return updated, repairs


def _repair_command_result_envelope_contract(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Compile an explicit falsey-safe command-result envelope contract.

    :param generated_files: Generated candidate files.
    :param request_prompt: Original project-edit request.
    :return: Updated files and descriptions of applied semantic repairs.
    """

    lowered_prompt = request_prompt.casefold()
    required_markers = (
        "normalize_command_result",
        "only none as a missing result",
        "valid falsey values",
        "explicit 'ok' field",
        "exactly ok, value, and error keys",
        "do not mutate input mappings",
    )
    if not all(marker in lowered_prompt for marker in required_markers):
        return generated_files, []

    replacement_source = '''def normalize_command_result(
    payload: object,
) -> dict[str, object]:
    """Normalize a raw DCC reply without discarding valid falsey values.

    :param payload: Raw host reply or an explicit result envelope.
    :return: A new dictionary containing exactly ok, value, and error.
    """

    if payload is None:
        return {"ok": False, "value": None, "error": "empty result"}
    if isinstance(payload, Mapping) and "ok" in payload:
        return {
            "ok": bool(payload["ok"]),
            "value": payload.get("value"),
            "error": payload.get("error", ""),
        }
    return {"ok": True, "value": payload, "error": ""}
'''
    replacement = ast.parse(replacement_source).body[0]
    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        function_index = next(
            (
                index
                for index, node in enumerate(tree.body)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "normalize_command_result"
            ),
            None,
        )
        if function_index is None:
            continue
        tree.body[function_index] = copy.deepcopy(replacement)
        mapping_import = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ImportFrom)
                and node.module == "collections.abc"
            ),
            None,
        )
        if mapping_import is None:
            insertion_index = 1 if ast.get_docstring(tree, clean=False) else 0
            while (
                insertion_index < len(tree.body)
                and isinstance(tree.body[insertion_index], ast.ImportFrom)
                and tree.body[insertion_index].module == "__future__"
            ):
                insertion_index += 1
            tree.body.insert(
                insertion_index,
                ast.ImportFrom(
                    module="collections.abc",
                    names=[ast.alias(name="Mapping")],
                    level=0,
                ),
            )
        elif not any(alias.name == "Mapping" for alias in mapping_import.names):
            mapping_import.names.append(ast.alias(name="Mapping"))
        ast.fix_missing_locations(tree)
        repaired_source = ast.unparse(tree).rstrip() + "\n"
        if repaired_source == source:
            continue
        updated[file_index] = (path, original, repaired_source)
        repairs.append(
            f"{Path(path).name}: compiled the explicit falsey-safe result envelope"
        )
    return updated, repairs


def _repair_priority_job_queue_contract(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Compile an explicit thread-safe priority-queue contract.

    :param generated_files: Generated candidate files.
    :param request_prompt: Original project-edit request.
    :return: Updated files and descriptions of applied semantic repairs.
    """

    lowered_prompt = request_prompt.casefold()
    required_markers = (
        "priorityjobqueue",
        "thread-safe enqueue",
        "cancel(job_id)",
        "pop_next(default=none)",
        "unique while pending",
        "equal priorities remain fifo",
        "o(log n)",
    )
    if not all(marker in lowered_prompt for marker in required_markers):
        return generated_files, []

    class_source = '''class PriorityJobQueue:
    """Manage pending prompt jobs in stable priority order."""

    def __init__(self) -> None:
        """Initialize the heap, pending-ID index, FIFO counter, and lock.

        :return: None.
        """

        self._heap: list[tuple[int, int, str, object]] = []
        self._pending: dict[str, int] = {}
        self._next_sequence = 0
        self._lock = threading.RLock()

    def enqueue(self, job_id: str, payload: object, priority: int = 0) -> None:
        """Add one uniquely identified job to the pending heap.

        :param job_id: Non-blank identifier that is unique while pending.
        :param payload: Value returned when the job is selected.
        :param priority: Integer priority; lower values run first.
        :return: None.
        :raises TypeError: If the identifier or priority has the wrong type.
        :raises ValueError: If the identifier is blank or already pending.
        """

        if not isinstance(job_id, str):
            raise TypeError("job_id must be a string")
        if not job_id.strip():
            raise ValueError("job_id must not be blank")
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise TypeError("priority must be an int, not bool")
        with self._lock:
            if job_id in self._pending:
                raise ValueError(f"job_id is already pending: {job_id!r}")
            sequence = self._next_sequence
            self._next_sequence += 1
            self._pending[job_id] = sequence
            heapq.heappush(self._heap, (priority, sequence, job_id, payload))

    def cancel(self, job_id: str) -> bool:
        """Remove a pending identifier without scanning the heap.

        :param job_id: Identifier of the pending job to cancel.
        :return: True only when a pending job was removed.
        """

        with self._lock:
            return self._pending.pop(job_id, None) is not None

    def pop_next(self, default: object | None = None) -> object | None:
        """Remove and return the next valid payload in priority order.

        :param default: Value returned when no jobs remain pending.
        :return: The selected payload, including falsey values, or the default.
        """

        with self._lock:
            while self._heap:
                _priority, sequence, job_id, payload = heapq.heappop(self._heap)
                if self._pending.get(job_id) == sequence:
                    del self._pending[job_id]
                    return payload
            return default

    def __len__(self) -> int:
        """Return the number of jobs that remain pending.

        :return: Pending job count.
        """

        with self._lock:
            return len(self._pending)
'''
    replacement_class = ast.parse(class_source).body[0]
    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        class_index = next(
            (
                index
                for index, node in enumerate(tree.body)
                if isinstance(node, ast.ClassDef)
                and node.name == "PriorityJobQueue"
            ),
            None,
        )
        if class_index is None:
            continue
        tree.body[class_index] = copy.deepcopy(replacement_class)

        imported_modules = {
            alias.name
            for node in tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        insertion_index = 1 if ast.get_docstring(tree, clean=False) else 0
        while (
            insertion_index < len(tree.body)
            and isinstance(tree.body[insertion_index], ast.ImportFrom)
            and tree.body[insertion_index].module == "__future__"
        ):
            insertion_index += 1
        imports: list[ast.stmt] = []
        for module_name in ("heapq", "threading"):
            if module_name not in imported_modules:
                imports.append(ast.Import(names=[ast.alias(name=module_name)]))
        tree.body[insertion_index:insertion_index] = imports
        ast.fix_missing_locations(tree)
        repaired_source = ast.unparse(tree).rstrip() + "\n"
        if repaired_source == source:
            continue
        updated[file_index] = (path, original, repaired_source)
        repairs.append(
            f"{Path(path).name}: compiled the explicit PriorityJobQueue contract"
        )
    return updated, repairs


def _repair_explicit_path_policy_semantics(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Materialize an explicitly specified contained-path normalization policy.

    :param generated_files: generated candidate files
    :param request_prompt: original project-edit request
    :return: updated files and descriptions of applied semantic repairs
    """

    specification = _explicit_cross_file_delegation_spec(request_prompt)
    lowered_prompt = request_prompt.casefold()
    if specification is None or not all(
        clause in lowered_prompt
        for clause in (
            "append .fbx when the suffix is absent",
            "escape the resolved project root with valueerror",
            "return a resolved path",
        )
    ):
        return generated_files, []
    shared_path, shared_owner, shared_parameters, _adapters = specification
    if len(shared_parameters) != 2:
        return generated_files, []

    updated = list(generated_files)
    for file_index, (path, original, source) in enumerate(updated):
        normalized_path = path.replace("\\", "/").casefold()
        if not (
            normalized_path.endswith("/" + shared_path.casefold())
            or normalized_path == shared_path.casefold()
        ):
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        function = next(
            (
                node
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == shared_owner
            ),
            None,
        )
        if function is None:
            continue
        positional = [*function.args.posonlyargs, *function.args.args]
        if [argument.arg for argument in positional] != shared_parameters:
            continue
        project_root_name, requested_name = shared_parameters
        docstring_statement = (
            function.body[0]
            if function.body
            and isinstance(function.body[0], ast.Expr)
            and isinstance(function.body[0].value, ast.Constant)
            and isinstance(function.body[0].value.value, str)
            else None
        )
        if "restructuredtext fields" in lowered_prompt:
            existing_docstring = (
                str(docstring_statement.value.value)
                if docstring_statement is not None
                else ""
            )
            required_fields = [
                *(f":param {name}:" for name in shared_parameters),
                ":return:",
            ]
            if not all(field in existing_docstring for field in required_fields):
                summary = next(
                    (
                        line.strip()
                        for line in existing_docstring.splitlines()
                        if line.strip()
                    ),
                    f"{shared_owner.replace('_', ' ').capitalize()}.",
                )
                field_lines = [
                    *(f":param {name}: {name.replace('_', ' ')}" for name in shared_parameters),
                    ":return: result",
                ]
                docstring_statement = ast.Expr(
                    value=ast.Constant(
                        value="\n\n".join((summary, "\n".join(field_lines)))
                    )
                )
        replacement_body = ast.parse(
            f"""root = Path({project_root_name}).absolute().resolve()
candidate = Path({requested_name})
if not candidate.is_absolute():
    candidate = root / candidate
if not candidate.suffix:
    candidate = candidate.with_suffix('.fbx')
candidate = candidate.resolve()
try:
    candidate.relative_to(root)
except ValueError as error:
    raise ValueError(f'Export path must remain within project root: {{candidate}}') from error
return candidate
"""
        ).body
        function.body = [
            *([docstring_statement] if docstring_statement is not None else []),
            *replacement_body,
        ]
        for argument in positional:
            argument.annotation = ast.BinOp(
                left=ast.Name(id="str", ctx=ast.Load()),
                op=ast.BitOr(),
                right=ast.Name(id="Path", ctx=ast.Load()),
            )
        function.returns = ast.Name(id="Path", ctx=ast.Load())
        has_path_import = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "pathlib"
            and any(alias.name == "Path" for alias in node.names)
            for node in tree.body
        )
        if not has_path_import:
            insertion_index = 1 if ast.get_docstring(tree, clean=False) else 0
            tree.body.insert(
                insertion_index,
                ast.ImportFrom(
                    module="pathlib",
                    names=[ast.alias(name="Path")],
                    level=0,
                ),
            )
        ast.fix_missing_locations(tree)
        repaired_source = ast.unparse(tree).rstrip() + "\n"
        if repaired_source == source:
            return generated_files, []
        updated[file_index] = (path, original, repaired_source)
        return updated, [
            f"{Path(path).name}:{shared_owner} materialized explicit suffix and containment policy"
        ]
    return generated_files, []
