import os
import tempfile
import unittest

temp = tempfile.TemporaryDirectory()
os.environ["DATA_DIR"] = temp.name
os.environ["SECRET_KEY"] = "test-only-secret-not-for-production"
os.environ["ADMIN_EMAIL"] = "admin@example.test"
os.environ["ADMIN_PASSWORD"] = "test-admin-password"
os.environ["COOKIE_SECURE"] = "0"
from app import app, make_pdf, FIELDS

class ResumeForgeTest(unittest.TestCase):
    def setUp(self):
        self.client=app.test_client()
        self.csrf=self.client.get("/api/session").json["csrf"]

    def request(self,method,path,data=None,client=None,csrf=None):
        return (client or self.client).open(path,method=method,json=data,headers={"X-CSRF-Token":csrf or self.csrf})

    def test_catalog_designs_and_pdf_rendering(self):
        catalog=self.client.get("/api/templates").json
        self.assertEqual(len(catalog),500)
        self.assertEqual(len({(t["family"],t["palette"],t["font"]) for t in catalog}),500)
        self.assertEqual(len({t["design"]["header"] for t in catalog}),10)
        self.assertEqual(len({t["design"]["section"] for t in catalog}),10)
        content={k:"Sample text for "+k for k in FIELDS}
        content["name"]="Alex Morgan"
        for t in catalog:
            with self.subTest(template=t["id"]):
                self.assertEqual(t["design"]["version"],2)
                self.assertTrue(make_pdf(content,t).read(4)==b"%PDF")
        home=self.client.get("/customer/login").get_data(as_text=True)
        self.assertIn('<dialog id="templateDialog"',home)
        self.assertIn('id="applyTemplate"',home)

    def test_full_customer_admin_flow(self):
        self.assertEqual(len(self.client.get("/api/templates").json),500)
        self.assertEqual(self.client.get("/api/resumes").status_code,401)
        self.assertEqual(self.client.post("/api/register",json={}).status_code,403)
        credentials={"email":"alice@example.test","password":"test-customer-password"}
        self.assertEqual(self.request("POST","/api/register",credentials).status_code,200)
        login=self.request("POST","/api/login",credentials)
        self.assertEqual(login.status_code,200)
        self.csrf=login.json["csrf"]
        self.assertEqual(self.client.get("/api/admin").status_code,403)
        r=self.request("POST","/api/resumes",{"title":"Backend role","template_id":1,"content":{"name":"Alice Example","skills":"Java, SQL","experience":"Built reliable APIs."},"consent":False})
        self.assertEqual(r.status_code,200)
        rid=r.json["id"]
        pdf=self.client.get(f"/api/resumes/{rid}/pdf")
        self.assertEqual(pdf.status_code,200)
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        self.assertEqual(self.client.get("/api/resumes").json[0]["downloads"],1)
        other=app.test_client()
        oc=other.get("/api/session").json["csrf"]
        bob={"email":"bob@example.test","password":"other-customer-password"}
        self.assertEqual(self.request("POST","/api/register",bob,other,oc).status_code,200)
        ol=self.request("POST","/api/login",bob,other,oc)
        self.assertEqual(other.get(f"/api/resumes/{rid}/pdf").status_code,404)
        self.assertEqual(other.get(f"/api/resumes/{rid}").status_code,404)
        # Use the same browser to verify both role sessions are independent.
        admin=self.client
        for path in ["/customer/login","/customer/register","/customer/dashboard","/admin/login","/admin/dashboard"]:
            self.assertEqual(admin.get(path).status_code,200)
        ac=admin.get("/admin/api/session").json["csrf"]
        self.assertNotEqual(ac,self.csrf)
        self.assertEqual(admin.get("/admin/api/admin").status_code,401)
        self.assertEqual(self.request("POST","/admin/api/login",credentials,admin,ac).status_code,403)
        al=self.request("POST","/admin/api/login",{"email":os.environ["ADMIN_EMAIL"],"password":os.environ["ADMIN_PASSWORD"]},admin,ac)
        self.assertEqual(al.status_code,200)
        ac=al.json["csrf"]
        self.assertEqual(admin.get("/api/session").json["user"]["role"],"customer")
        self.assertEqual(admin.get("/admin/api/session").json["user"]["role"],"admin")
        self.assertEqual(self.request("POST","/admin/api/logout",client=admin,csrf=self.csrf).status_code,403)
        self.assertEqual(admin.get("/admin/api/admin").status_code,200)
        self.assertEqual(admin.get(f"/admin/api/admin/resumes/{rid}").status_code,403)
        self.assertEqual(self.request("PATCH",f"/api/resumes/{rid}/consent",{"consent":True}).status_code,200)
        self.assertEqual(admin.get(f"/admin/api/admin/resumes/{rid}").json["content"]["name"],"Alice Example")
        self.request("PATCH",f"/api/resumes/{rid}/consent",{"consent":False})
        self.assertEqual(admin.get(f"/admin/api/admin/resumes/{rid}").status_code,403)
        result=self.request("POST","/admin/api/admin/templates",{"name":"Custom","family":2,"palette":1,"font":3},admin,ac)
        self.assertEqual(result.status_code,200)
        self.assertEqual(len(self.client.get("/api/templates").json),501)
        self.request("PATCH",f"/admin/api/admin/templates/{result.json['id']}",{"active":False},admin,ac)
        self.assertEqual(len(self.client.get("/api/templates").json),500)
        self.assertEqual(self.request("DELETE",f"/api/resumes/{rid}").status_code,200)
        self.assertEqual(self.client.get(f"/api/resumes/{rid}/pdf").status_code,404)
        self.assertEqual(self.request("POST","/admin/api/logout",client=admin,csrf=ac).status_code,200)
        self.assertEqual(admin.get("/admin/api/admin").status_code,401)
        self.assertEqual(admin.get("/api/session").json["user"]["role"],"customer")

if __name__=="__main__":
    unittest.main()
