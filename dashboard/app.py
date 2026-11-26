import streamlit as st

st.set_page_config(page_title="SalesPilot AI", layout="wide")

navigation = st.navigation(
    [
        st.Page("views/overview.py", title="Sales overview", default=True),
        st.Page("views/rfqs.py", title="RFQs"),
        st.Page("views/quotations.py", title="Quotations"),
        st.Page("views/leads.py", title="Leads and follow-ups"),
        st.Page("views/approvals.py", title="Approvals"),
        st.Page("views/evalops.py", title="EvalOps"),
    ]
)
navigation.run()
