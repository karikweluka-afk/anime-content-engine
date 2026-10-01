from app.infrastructure.compute_pool import ComputeNode, compute_pool_capacity, choose_node, normalize_class


def test_compute_pool_adds_independent_workers():
    nodes = [
        ComputeNode('oracle', 2, 12, ('light','heavy'), persistent=True),
        ComputeNode('burst-a', 2, 8, ('heavy',), persistent=False, burst=True),
        ComputeNode('music-a', 1, 4, ('music',), persistent=False, burst=True),
    ]
    heavy = compute_pool_capacity(nodes, 'heavy')
    assert heavy['cpu'] == 4
    assert heavy['memory_gb'] == 20
    assert heavy['persistent_nodes'] == 1
    assert heavy['burst_nodes'] == 1


def test_compute_class_is_normalized_and_node_selection_prefers_persistent():
    assert normalize_class('HEAVY') == 'heavy'
    nodes = [
        ComputeNode('burst', 4, 16, ('heavy',), persistent=False, burst=True),
        ComputeNode('persistent', 2, 8, ('heavy',), persistent=True),
    ]
    assert choose_node(nodes, 'heavy').node_id == 'persistent'
