"""State statutes are looked for only near a section sign: nothing that the
whole text would have given is to be missed."""

import unittest

import state_statutes as ss

CITES = (
    "Ala. Code § 13A-5-40", "Alaska Stat. § 11.41.100", "Ariz. Rev. Stat. Ann. § 13-1105(A)(1)",
    "Ark. Code Ann. § 5-10-101", "Colo. Rev. Stat. § 18-3-102", "Conn. Gen. Stat. § 53a-54b",
    "Fla. Stat. § 921.141", "O.C.G.A. § 16-5-1", "Ga. Code Ann. § 16-5-1", "Haw. Rev. Stat. § 707-701",
    "Idaho Code § 18-4003", "Ind. Code § 35-42-1-1", "Iowa Code § 707.2", "Kan. Stat. Ann. § 21-5401",
    "KRS § 507.020", "Mich. Comp. Laws § 750.316", "MCL § 750.316", "M.C.L.A. § 750.316",
    "Minn. Stat. § 609.185", "Miss. Code Ann. § 97-3-19", "Mo. Rev. Stat. § 565.020",
    "Mont. Code Ann. § 45-5-102", "Neb. Rev. Stat. § 28-303", "N.R.S. § 200.030",
    "RSA § 630:1", "N.H. Rev. Stat. Ann. § 630:1", "N.M. Stat. Ann. § 30-2-1", "N.M.StatAnn. § 30-9-17",
    "N.C. Gen. Stat. § 14-17", "N.D. Cent. Code § 12.1-16-01", "Ohio Rev. Code Ann. § 2903.01",
    "ORS § 163.095", "R.I. Gen. Laws § 11-23-1", "S.C. Code Ann. § 16-3-20",
    "S.D. Codified Laws § 22-16-4", "Tenn. Code Ann. § 39-13-202", "Utah Code Ann. § 76-5-202",
    "Va. Code Ann. § 18.2-31", "RCW § 10.95.020", "W. Va. Code § 61-2-1", "Wis. Stat. § 940.01",
    "Wyo. Stat. Ann. § 6-2-101", "D.C. Code § 22-2101", "Del. Code Ann. tit. 11, § 636",
    "Me. Rev. Stat. tit. 17, § 201", "Okla. Stat. tit. 21, § 701.7", "Vt. Stat. Ann. tit. 13, § 2301",
    "Cal. Penal Code § 187(a)", "CAL. HEALTH & SAFETY CODE § 11350", "Tex. Penal Code Ann. § 19.03",
    "N.Y. Penal Law § 125.27", "Md. Code Ann., Crim. Law § 2-201", "18 Pa. Cons. Stat. § 2502",
    "42 Pa.C.S. § 9711", "735 ILCS 5/2-1401", "720 Ill. Comp. Stat. 5/9-1",
    "Mass. Gen. Laws ch. 265, § 1", "M.G.L. c. 265, § 1", "La. Rev. Stat. Ann. § 14:30",
    "La. R.S. § 14:30", "La. Civ. Code art. 2315", "N.J. Stat. Ann. § 2C:11-3", "N.J.S.A. § 2C:11-3",
    "Cal. Penal Code section 187", "Fla. Stat. Sec. 921.141",
)


class PlacesTests(unittest.TestCase):
    def test_every_state_s_form_is_found_where_it_lies(self):
        for cite in CITES:
            text = "word " * 300 + f"See {cite}; " + "word " * 300
            whole = ss._scan(ss._PATTERNS, text)
            self.assertEqual(len(whole), 1, cite)
            self.assertEqual(ss.iter_cites(text), whole, cite)

    def test_many_of_them_one_after_another(self):
        for pad in (1, 40, 90, 500):
            text = ("x " * pad).join(f"{cite} (West 2020); " for cite in CITES)
            self.assertEqual(ss.iter_cites(text), ss._scan(ss._PATTERNS, text))

    def test_a_federal_section_is_not_where_to_look(self):
        text = "under 42 U.S.C. § 1983 and 29 C.F.R. § 1614.105, " * 50
        self.assertEqual(ss._near_signs(text), [])


if __name__ == "__main__":
    unittest.main()
