-- Incomplete failures to appear on open cases. Return the deadline and
-- prior compliance count without deciding when to send a reminder.
SELECT
    c.CaseNumber,
    cc.ComplianceType,
    cc.CreateDate,
    cc.RequiredBy,
    p.FirstName,
    pp.PhoneNumber,
    (
        SELECT COUNT(*)
        FROM dbo.tblCaseCompliance prev
        WHERE prev.CaseID = cc.CaseID AND prev.CreateDate < cc.CreateDate
    ) AS PriorComplianceCases
FROM dbo.tblCaseCompliance cc
INNER JOIN dbo.tblCase c ON c.CaseID = cc.CaseID
INNER JOIN dbo.tblParty p ON p.PartyID = c.FirstDefendantID
LEFT JOIN dbo.tblPartyPhone pp ON pp.PartyID = p.PartyID
WHERE c.CaseStatus = 'OPEN'
    AND cc.Complete = 0
    AND cc.ComplianceType IN ('FTA', 'FTASB')
ORDER BY c.CaseNumber, cc.CaseComplianceID, pp.PhoneNumber;
