from research_memory import graph
from research_memory.graph import NodeRef


def test_create_age_nodes_batches_cypher_calls(monkeypatch):
    calls = []

    def record_cypher(conn, graph_name, cypher):
        calls.append((graph_name, cypher))

    monkeypatch.setattr(graph, "execute_cypher", record_cypher)
    nodes = [
        NodeRef("document", 1, "document:1", "Document", "One", {}),
        NodeRef("document", 2, "document:2", "Document", "Two", {}),
        NodeRef("chunk", 3, "chunk:3", "Chunk", "Three", {}),
    ]

    graph.create_age_nodes(object(), "test_graph", nodes, batch_size=2)

    assert len(calls) == 2
    assert calls[0][0] == "test_graph"
    assert calls[0][1].count("(:") == 2
    assert calls[1][1].count("(:") == 1


def test_create_age_edges_batches_direct_inserts(monkeypatch):
    calls = []

    def record_insert(conn, graph_name, label, rows):
        calls.append((graph_name, label, rows))

    monkeypatch.setattr(
        graph,
        "age_node_key_map",
        lambda conn, graph_name: {
            "document:1": "1001",
            "chunk:1": "2001",
            "document:2": "1002",
            "chunk:2": "2002",
            "document:3": "1003",
            "chunk:3": "2003",
        },
    )
    monkeypatch.setattr(graph, "insert_age_edge_batch", record_insert)
    edges = [
        {
            "from_node_key": "document:1",
            "to_node_key": "chunk:1",
            "relationship_type": "has_chunk",
            "status": "active",
            "confidence": 1.0,
            "factual": True,
            "metadata": {},
        },
        {
            "from_node_key": "document:2",
            "to_node_key": "chunk:2",
            "relationship_type": "has_chunk",
            "status": "active",
            "confidence": 1.0,
            "factual": True,
            "metadata": {},
        },
        {
            "from_node_key": "document:3",
            "to_node_key": "chunk:3",
            "relationship_type": "has_chunk",
            "status": "active",
            "confidence": 1.0,
            "factual": True,
            "metadata": {},
        },
    ]

    graph.create_age_edges(object(), "test_graph", edges, batch_size=2)

    assert len(calls) == 2
    assert calls[0][0] == "test_graph"
    assert calls[0][1] == "HAS_CHUNK"
    assert len(calls[0][2]) == 2
    assert len(calls[1][2]) == 1
