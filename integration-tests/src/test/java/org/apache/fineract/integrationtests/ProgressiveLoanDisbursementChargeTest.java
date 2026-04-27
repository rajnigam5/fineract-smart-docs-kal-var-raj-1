package org.apache.fineract.integrationtests;

import java.math.BigDecimal;
import java.util.HashMap;
import org.apache.fineract.client.models.GetLoansLoanIdResponse;
import org.apache.fineract.client.models.PostClientsResponse;
import org.apache.fineract.client.models.PostLoanProductsResponse;
import org.apache.fineract.integrationtests.common.ClientHelper;
import org.apache.fineract.integrationtests.common.Utils;
import org.apache.fineract.integrationtests.common.charges.ChargesHelper;
import org.junit.jupiter.api.Assertions;
import org.junit.jupiter.api.Test;

public class ProgressiveLoanDisbursementChargeTest extends BaseLoanIntegrationTest {

    @Test
    public void testDisbursementChargeLifecycle() {
        final PostClientsResponse client = clientHelper.createClient(ClientHelper.defaultClientCreationRequest());

        runAt("1 January 2024", () -> {
            final HashMap<String, Object> chargeMap = new HashMap<>();
            chargeMap.put("name", Utils.uniqueRandomStringGenerator("Fee_", 6));
            chargeMap.put("amount", 10.0);
            chargeMap.put("currencyCode", "USD");
            chargeMap.put("chargeTimeType", 1);
            chargeMap.put("chargeAppliesTo", 1);
            chargeMap.put("chargeCalculationType", 1);
            chargeMap.put("penalty", false);
            chargeMap.put("active", true);
            chargeMap.put("locale", "en");
            chargeMap.put("monthDayFormat", "dd MMMM");

            final Integer chargeId = ChargesHelper.createCharges(requestSpec, responseSpec, Utils.convertToJson(chargeMap));

            PostLoanProductsResponse loanProduct = loanProductHelper
                    .createLoanProduct(create4IProgressive().principal(100.0).numberOfRepayments(6).interestRatePerPeriod(7.0));

            Long loanId = applyAndApproveProgressiveLoan(client.getClientId(), loanProduct.getResourceId(), "1 January 2024", 100.0, 7.0, 6,
                    request -> {});

            final HashMap<String, Object> loanChargeMap = new HashMap<>();
            loanChargeMap.put("chargeId", chargeId);
            loanChargeMap.put("amount", 10.0);
            loanChargeMap.put("dueDate", "1 January 2024");
            loanChargeMap.put("dateFormat", "dd MMMM yyyy");
            loanChargeMap.put("locale", "en");

            Utils.performServerPost(requestSpec, responseSpec, "/loans/" + loanId + "/charges?tenantIdentifier=default",
                    Utils.convertToJson(loanChargeMap), null);

            disburseLoan(loanId, BigDecimal.valueOf(100.0), "1 January 2024");

            final GetLoansLoanIdResponse loanDetails = this.loanTransactionHelper.getLoan(requestSpec, responseSpec, loanId.intValue());

            Assertions.assertEquals(10.0, loanDetails.getSummary().getFeeChargesCharged().doubleValue(), "Fee mismatch in summary!");

            boolean feeExistsInPeriods = loanDetails.getRepaymentSchedule().getPeriods().stream()
                    .anyMatch(period -> period.getFeeChargesDue() != null && period.getFeeChargesDue().doubleValue() > 0);

            Assertions.assertTrue(feeExistsInPeriods, "Charge MUST show up in the repayment schedule periods!");

            final HashMap<String, Object> repaymentMap = new HashMap<>();
            repaymentMap.put("transactionDate", "01 February 2024");
            repaymentMap.put("transactionAmount", "27.25");
            repaymentMap.put("dateFormat", "dd MMMM yyyy");
            repaymentMap.put("locale", "en");

            Utils.performServerPost(requestSpec, responseSpec,
                    "/loans/" + loanId + "/transactions?command=repayment&tenantIdentifier=default", Utils.convertToJson(repaymentMap),
                    null);

            final GetLoansLoanIdResponse updatedDetails = this.loanTransactionHelper.getLoan(requestSpec, responseSpec, loanId.intValue());
            Assertions.assertEquals(0.0, updatedDetails.getSummary().getFeeChargesOutstanding().doubleValue(), "Fee should be fully paid!");
        });
    }
}
