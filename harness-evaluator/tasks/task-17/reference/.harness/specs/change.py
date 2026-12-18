from harness import Spec

spec = Spec(
    id="search-pagination",
    description="Add search_page(products, query, page, page_size) returning one page of search() results and the total count.",
    constraints=[
        "Build on catalog.search.search; do not change its ordering.",
        "Pages are 1-based.",
    ],
    acceptance_criteria=[
        "Returns results page_size*(page-1) .. page_size*page-1 of search() for a valid page.",
        "Returns an empty page with the correct total when page is beyond the last page.",
        "Raises ValueError when page is less than 1 or page_size is less than 1.",
    ],
    target_file="catalog/search.py",
    reference_files=["catalog/search.py"],
    language="python",
)
