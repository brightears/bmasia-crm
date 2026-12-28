# Test API Endpoint

Test a specific API endpoint on the production server.

## Usage
```
/test-api [endpoint]
```

Examples:
- `/test-api companies` - Test companies list
- `/test-api email-templates` - Test email templates
- `/test-api contracts` - Test contracts list

## Steps
Never log in with a password written down in this repository, and don't ask for one in the chat.

1. Without a login, check that the endpoint exists and is protected:
```bash
curl -s -o /dev/null -w "%{http_code}\n" "https://bmasia-crm.onrender.com/api/v1/{endpoint}/"
```
Expected: 401. A 404 means the address is wrong, a 500 means the backend has an error.

2. To see the data, ask Norbert to sign in on https://bmasia-crm-frontend.onrender.com and open the page
   that uses the endpoint. Only look; don't change or send anything.

3. Report the status code, what the page showed, and any errors. If nobody signed in, say that the data
   was not checked.

## Common Endpoints
| Endpoint | Description |
|----------|-------------|
| companies | List companies |
| contacts | List contacts |
| contracts | List contracts |
| quotes | List quotes |
| invoices | List invoices |
| email-templates | List email templates |
| email-sequences | List email sequences |
| sequence-enrollments | List enrollments |

## Base URL
https://bmasia-crm.onrender.com/api/v1/
